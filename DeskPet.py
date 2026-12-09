"""
# DeskPet.py
# The DeskPet controller. It follows the DeskPet state chart (13 states, numbered 0-12)
# and uses the provided Pico library classes without changing them.
#
# How to use: copy this file to the Pico together with the library files and Tune.py,
# then run it (or let main.py run it).
#
# What is in this file
#   Helper functions   - center(), wrap(), plural(): small tools for building screen text
#   ExpressionDisplay  - the second screen, which shows DeskPet's face
#   PettingSensor      - the distance sensor, adjusted so it only notices a real hand
#   QueuedStateModel   - a StateModel that collects button/sensor events in a waiting line
#   Sequencer          - plays a tune on the buzzer without freezing the program
#   DeskPetController  - the main class: states, transitions, screens, sounds and timers
#
# Event names used for the red button
#   red_press        - the red button was pushed down
#   red_release      - the red button was let go
#   red_short_press  - red was let go before 3 seconds (RED_HOLD_MS) had passed
#   red_long_press   - red has been held for 3 seconds (it fires while still held down)
"""

import time
from machine import Pin, SoftI2C

from Log import *
from Displays import LCDDisplay
from Buzzer import PassiveBuzzer, tones
from Button import Button
from Sensors import DigitalSensor
from Sensors_advanced import UltrasonicSensor
from Counters import SoftwareTimer, UpDownCounter
from StateModel import StateModel
from Tune import TUNES

# ======================================================================
# Configuration - change these to match your build
# ======================================================================
TEXT_SDA, TEXT_SCL = 0, 1          # LCD that shows text
FACE_SDA, FACE_SCL = 8, 9          # LCD that shows the facial expression
HALL_PIN = 17                      # Hall effect (magnetic) sensor
BUZZER_PIN = 16
USS_TRIGGER, USS_ECHO = 12, 11     # proximity (ultrasonic) sensor
BLUE_PIN, YELLOW_PIN, GREEN_PIN, RED_PIN = 21, 15, 13, 14

TEXT_LCD_ADDR = None               # None = auto-detect the I2C address
FACE_LCD_ADDR = None
HALL_LOW_ACTIVE = True             # True if the Hall sensor's pin reads 0 (LOW) when the magnet is near.
                                   # If feeding never triggers, or triggers all the time, change this to False
PET_DISTANCE_CM = 3.0              # a hand closer than this counts as petting (almost touching).
                                   # HC-SR04 sensors can't measure much under ~2 cm, so don't go lower
LOG_LEVEL = ERROR                  # ERROR = only show problems. Use ALL to see every library log message
POWER_OFF_SOUND = True             # True = play the power-off sound when DeskPet enters Off Mode
RED_HOLD_MS = 3000                 # how long (in milliseconds) red must be held to turn DeskPet off

# ======================================================================
# States
# ======================================================================
(GREETING, IDLE, WAITING1, WAITING2, SLEEP, AWAKE, FEEDING, PETTING,
 TUNE, TIMER_SELECT, TIMER_RUNNING, TIMER_ENDED, OFF) = range(13)

# Holding the red button for 3 seconds turns DeskPet off from these states
HOLD_STATES = (GREETING, IDLE, WAITING1, WAITING2, SLEEP, AWAKE, FEEDING, PETTING,
               TUNE, TIMER_SELECT)

# Custom character slots on the text LCD
HEART_SLOT = 0
NOTE_SLOT = 1
HEART = [0x0A, 0x1F, 0x1F, 0x1F, 0x0E, 0x04, 0x00, 0x00]
NOTE = [0x02, 0x03, 0x02, 0x02, 0x0E, 0x1E, 0x0C, 0x00]
HEART_CHAR = chr(HEART_SLOT)
NOTE_CHAR = chr(NOTE_SLOT)

# Facial expressions (line 1, line 2) - from the Expression and Text Requirements
FACES = {
    GREETING:      ('^ ^', 'U'),
    IDLE:          ('O O', 'U'),
    WAITING1:      ('o o', '__'),
    WAITING2:      ('o o', 'n'),
    SLEEP:         ('_ _', 'o'),
    AWAKE:         ('o o', 'o'),
    'feeding':     ('^ ^', 'w'),
    'fed':         ('^ ^', 'U'),
    'petting':     ('^ ^', 'O'),
    'petted':      ('^ ^', 'U'),
    TUNE:          ('^ ^', 'O'),
    TIMER_SELECT:  ('O O', 'U'),
    TIMER_RUNNING: ('_ _', 'U'),
    TIMER_ENDED:   ('O O', 'U'),
}

# Sound effects: lists of (frequency Hz, duration ms). Frequency 0 = silence.
SOUNDS = {
    'greeting':     [(tones['C5'], 120), (tones['E5'], 120), (tones['G5'], 120), (tones['C6'], 300)],
    'bored':        [(tones['E4'], 350), (0, 100), (tones['E4'], 350)],
    'sad':          [(tones['E4'], 350), (tones['D4'], 350), (tones['C4'], 600)],
    'sleep':        [(tones['G4'], 300), (tones['E4'], 300), (tones['C4'], 600)],
    'awake':        [(tones['C5'], 100), (tones['G5'], 100), (tones['C6'], 250)],
    'eating':       [(tones['A3'], 80), (0, 60), (tones['A3'], 80), (0, 60),
                     (tones['A3'], 80), (0, 60), (tones['A3'], 80)],
    'happy':        [(tones['C5'], 100), (tones['E5'], 100), (tones['G5'], 100), (tones['C6'], 250)],
    'affectionate': [(tones['E5'], 300), (tones['G5'], 300), (tones['A5'], 300),
                     (tones['G5'], 300), (tones['C6'], 600)],
    'confirm':      [(tones['C5'], 100), (tones['G5'], 150)],
    'power_off':    [(tones['C6'], 120), (tones['G5'], 120), (tones['E5'], 120), (tones['C5'], 250)],
}

# The "timer done" sound repeats until the red button is pressed (handled without blocking)
TIMER_DONE_FREQS = [tones['A5'], 0, tones['A5'], 0, tones['A5'], 0]
TIMER_DONE_DURS = [150, 100, 150, 100, 150, 1100]


# ======================================================================
# Helpers
# ======================================================================
WIDTH = 16


def center(text):
    """
    Add spaces around some text so it sits in the middle of a 16-character screen line.

    The screens are 16 characters wide. If the text is shorter than that, spaces are added
    on both sides. If one space is left over, it goes on the right. Text that is longer than
    16 characters is cut off. (MicroPython strings have no built-in center() method, so we
    write our own.)

    Parameters
    ----------
    text : str - the words to center

    Returns
    -------
    str - a string that is exactly 16 characters long
    """
    n = len(text)
    if n >= WIDTH:
        return text[:WIDTH]
    left = (WIDTH - n) // 2
    return ' ' * left + text + ' ' * (WIDTH - n - left)


def wrap(text):
    """
    Split a message into at most two lines of up to 16 characters, without cutting any word in half.

    Whole words are put on line 1 until the next word would not fit. Everything left over
    goes on line 2. For example, wrap("DeskPet liked the food!") gives
    ["DeskPet liked", "the food!"].

    Parameters
    ----------
    text : str - the message to split

    Returns
    -------
    list[str] - one line if the message fits on a single line, otherwise two lines
    """
    words = text.split(' ')
    line1 = words[0]
    i = 1
    while i < len(words) and len(line1) + 1 + len(words[i]) <= WIDTH:
        line1 += ' ' + words[i]
        i += 1
    line2 = ' '.join(words[i:])
    if line2:
        return [line1, line2]
    return [line1]


def plural(n, word):
    """
    Join a number and a word, adding an 's' to the word unless the number is 1.

    For example, plural(1, 'minute') gives '1 minute' and plural(5, 'minute') gives '5 minutes'.

    Parameters
    ----------
    n : int - the number
    word : str - the singular form of the word, such as 'minute'

    Returns
    -------
    str - the number and the word together
    """
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


# ======================================================================
# Library extensions (subclasses - the provided files are untouched)
# ======================================================================
class ExpressionDisplay(LCDDisplay):
    """
    The second screen, which shows DeskPet's face.

    DeskPet has two 16x2 screens. The text screen uses pins GP0 and GP1, and the face screen
    uses pins GP8 and GP9. I2C is the two-wire connection that the Pico uses to talk to a
    screen. The provided LCDDisplay class always uses the Pico's built-in hardware I2C bus
    number 0, and both pairs of pins belong to that same bus, so the two screens would
    clash. To avoid this, this class talks to the face screen with software I2C, which can
    use any pins.

    All other methods (showText, reset, addShape and so on) are inherited from LCDDisplay.

    Extends: LCDDisplay (Displays.py)
    """

    def __init__(self, sda, scl, i2c_addr=None):
        """
        Connect to the face screen.

        Sets up software I2C on the given pins, finds the screen's address if one was not given,
        and creates the screen object that the inherited methods (like showText) use.

        Parameters
        ----------
        sda : int - pin number of the I2C data wire
        scl : int - pin number of the I2C clock wire
        i2c_addr : int or None - the screen's I2C address (such as 0x27). None means search for it.

        Raises
        ------
        ValueError - if nothing answers on the wires (check the wiring)
        """
        Log.i("ExpressionDisplay (software I2C) Constructor")
        i2c = SoftI2C(sda=Pin(sda), scl=Pin(scl), freq=100000)
        if i2c_addr is None:
            devices = i2c.scan()
            if not devices:
                raise ValueError('No I2C devices found on the expression display - check wiring.')
            matched = [a for a in devices if (0x20 <= a <= 0x27) or (0x38 <= a <= 0x3F)]
            i2c_addr = matched[0] if matched else devices[0]
        from pico_i2c_lcd import I2cLcd
        self._lcd = I2cLcd(i2c, i2c_addr, 2, 16)
        self._working = False


class PettingSensor(UltrasonicSensor):
    """
    The distance sensor that notices a hand almost touching DeskPet (petting).

    The provided UltrasonicSensor returns -1 when no echo comes back (nothing is in front of
    it), and its tripped() method treats -1 as "very close". That would make DeskPet think it
    is being petted all the time. This class fixes that: -1 is ignored, the sensor is measured
    at most once every 100 ms, and it can be switched off with the enabled attribute in states
    where petting means nothing.

    Extends: UltrasonicSensor (Sensors_advanced.py)

    Attributes
    ----------
    enabled : bool - when False, tripped() always answers False and nothing is measured
    _lastMeasure : int - time of the last measurement, in milliseconds (from time.ticks_ms)
    _lastTripped : bool - the answer from the last measurement
    """

    def __init__(self, **kwargs):
        """
        Create the sensor and start with it switched off.

        Accepts the same keyword arguments as UltrasonicSensor (trigger, echo, name, lowActive,
        threshold) and passes them straight on to it.

        Parameters
        ----------
        **kwargs - the keyword arguments for UltrasonicSensor.__init__
        """
        super().__init__(**kwargs)
        self.enabled = False
        self._lastMeasure = 0
        self._lastTripped = False

    def tripped(self) -> bool:
        """
        Say whether a hand is close enough to count as petting.

        This replaces UltrasonicSensor.tripped(). If the sensor is switched off, the answer is
        always False. Otherwise the distance is measured, but never more often than every 100 ms;
        in between, the previous answer is repeated. A reading of -1 (no echo) never counts.

        Returns
        -------
        bool - True if the distance is more than 0 and less than the threshold (PET_DISTANCE_CM)
        """
        if not self.enabled:
            self._lastTripped = False
            return False
        now = time.ticks_ms()
        if time.ticks_diff(now, self._lastMeasure) < 100:
            return self._lastTripped
        self._lastMeasure = now
        d = self.distance()
        self._lastTripped = (0 < d < self._threshold)
        return self._lastTripped


class QueuedStateModel(StateModel):
    """
    A StateModel that puts button and sensor events into a waiting line (a queue) instead of
    handling them straight away.

    Buttons and the Hall sensor report an event the instant it happens, which could be in the
    middle of the main loop writing to a screen. Handling the event at that exact moment could
    mess up the screen. So this class only adds the event's name to a list. The controller
    then handles the list at a safe moment, once per loop, by calling drain().

    Extends: StateModel (StateModel.py)

    Attributes
    ----------
    _pending : list[str] - names of the events that are waiting to be handled, oldest first
    """

    def __init__(self, numstates, handler, debug=False):
        """
        Create the state model with an empty waiting line.

        Parameters
        ----------
        numstates : int - how many states the model has (13 for DeskPet)
        handler : object - the object with stateEntered, stateLeft, stateDo and stateEvent
            methods (the DeskPetController)
        debug : bool - True prints each state change in the Shell (default False)
        """
        super().__init__(numstates, handler, debug)
        self._pending = []

    def buttonPressed(self, name):
        """
        Called automatically by a Button when it is pushed down.

        Adds '<name>_press' (for example 'red_press') to the waiting line instead of handling it now.

        Parameters
        ----------
        name : str - the button's name, such as 'red'
        """
        self._pending.append(f'{name}_press')

    def buttonReleased(self, name):
        """
        Called automatically by a Button when it is let go.

        Adds '<name>_release' (for example 'red_release') to the waiting line.

        Parameters
        ----------
        name : str - the button's name, such as 'red'
        """
        self._pending.append(f'{name}_release')

    def sensorTripped(self, name):
        """
        Called automatically by a digital sensor when it triggers.

        Adds '<name>_trip' (for example 'magnetic_sensor_trip') to the waiting line.

        Parameters
        ----------
        name : str - the sensor's name, such as 'magnetic_sensor'
        """
        self._pending.append(f'{name}_trip')

    def sensorUntripped(self, name):
        """
        Called automatically by a digital sensor when it stops triggering.

        Adds '<name>_untrip' to the waiting line.

        Parameters
        ----------
        name : str - the sensor's name, such as 'magnetic_sensor'
        """
        self._pending.append(f'{name}_untrip')

    def clearQueue(self):
        """
        Throw away every event in the waiting line without handling it.

        The controller calls this (through _afterBlocking) after each pause where DeskPet is
        "busy" - the 5-second pauses in Greeting, Awake, Feeding and Petting. Buttons pressed
        during a pause are ignored instead of acting when the pause ends.
        """
        self._pending = []

    def drain(self):
        """
        Handle every event in the waiting line, oldest first.

        Each event is passed to the state model's processEvent, which follows the transition
        table (and calls stateEvent if the event has no transition in the current state).
        Called once per loop from DeskPetController.stateDo().
        """
        while self._pending:
            self.processEvent(self._pending.pop(0))


class Sequencer:
    """
    Plays a list of notes on the buzzer without freezing the program.

    Each note is a "step": a pitch (a frequency in Hz, where 0 means silence) and a length in
    milliseconds. If the program simply waited for each note to finish, the buttons would stop
    working during a tune. Instead, start() only records the start time, and update() - which
    is called on every pass of the main loop - checks how much time has passed and switches
    the buzzer to the correct note.

    Attributes
    ----------
    _buz : PassiveBuzzer - the buzzer that makes the sound
    _freqs : list[int] - the pitch of each step in Hz (0 = silence)
    _durs : list[int] - the length of each step in ms
    _ends : list[int] - for each step, how many ms after the start it finishes
    _total : int - the length of the whole sequence in ms
    _start : int - the time the sequence started, in ms (from time.ticks_ms)
    _idx : int - the number of the step that is sounding now (-1 before the first step)
    _loop : bool - True to start again from the beginning when the end is reached
    _active : bool - True while a sequence is playing
    """

    def __init__(self, buzzer):
        """
        Create a sequencer that is not playing anything yet.

        Parameters
        ----------
        buzzer : PassiveBuzzer - the buzzer to play on
        """
        self._buz = buzzer
        self._freqs = []
        self._durs = []
        self._ends = []
        self._total = 0
        self._start = 0
        self._idx = -1
        self._loop = False
        self._active = False

    def start(self, freqs, durs, loop=False):
        """
        Start playing a sequence of notes. A sequence that was already playing is replaced.

        This returns straight away; the notes are played by update() as time passes.

        Parameters
        ----------
        freqs : list[int] - the pitch of each step in Hz (0 = silence)
        durs : list[int] - the length of each step in ms (same length as freqs)
        loop : bool - True to repeat until stop() is called (default False)
        """
        self._freqs = freqs
        self._durs = durs
        self._ends = []
        t = 0
        for d in durs:
            t += d
            self._ends.append(t)
        self._total = t
        self._start = time.ticks_ms()
        self._idx = -1
        self._loop = loop
        self._active = True
        self.update()

    def stop(self):
        """
        Stop the sequence and silence the buzzer. It is safe to call this when nothing is playing.
        """
        self._active = False
        self._buz.stop()

    def update(self):
        """
        Make the buzzer play the right note for the time that has passed.

        Call this often (every pass of the main loop). It works out which step the sequence should
        be on now, and changes the buzzer's note only if that step has changed.

        Returns
        -------
        bool - True while the sequence is still playing. False once a sequence that does not loop
            has finished (the buzzer is silenced too), or if nothing is playing.
        """
        if not self._active:
            return False                          # nothing is playing
        # el = how many milliseconds have passed since the sequence started
        el = time.ticks_diff(time.ticks_ms(), self._start)
        if el >= self._total:
            # We are past the end of the last note
            if self._loop:
                el = el % self._total             # looping: wrap back around to the start
            else:
                self.stop()                       # finished: silence the buzzer
                return False
        # Find which step the time el falls in. Start looking from the step that was playing
        # last time, because steps only move forward...
        i = self._idx if self._idx >= 0 else 0
        # ...unless the time wrapped back to before that step began (a looping sequence),
        # in which case start looking from the first step again.
        if el < self._ends[i] - self._durs[i]:    # (end time - length = start time of step i)
            i = 0
        while el >= self._ends[i]:
            i += 1                                # step i has already ended, so try the next
        # Only touch the buzzer when we have moved on to a new step
        if i != self._idx:
            self._idx = i
            self._buz.play(self._freqs[i])        # frequency 0 stops the sound
        return True


# ======================================================================
# The controller
# ======================================================================
class DeskPetController:
    """
    The DeskPet controller: the main class of the program.

    It creates all the hardware (two screens, buzzer, four buttons, two sensors), the timers
    and the state model, and it carries out the actions of every state in the state diagram.

    The state model calls four methods on this class (they are called "handler" methods):
    stateEntered, stateLeft, stateDo and stateEvent. Every other method here helps those four.

    Attributes (public)
    -------------------
    lcd : LCDDisplay - the text screen (SDA GP0, SCL GP1)
    face : ExpressionDisplay - the face screen (SDA GP8, SCL GP9)
    buzzer : PassiveBuzzer - plays sounds and tunes
    seq : Sequencer - plays tunes and the timer-done sound without freezing the program
    blue, yellow, green, red : Button - the four buttons
    foodSensor : DigitalSensor - the Hall effect sensor that notices the food magnet
    pettingSensor : PettingSensor - the distance sensor that notices petting
    inactivityTimer : SoftwareTimer - the timer that moves Idle -> Waiting 1 -> Waiting 2 -> Sleep
    countdownTimer : SoftwareTimer - the timer for the custom countdown
    countdownCounter : UpDownCounter - the minutes chosen in Timer Selection (1 to 60)
    sm : QueuedStateModel - the state model that runs this controller
    tunes : list[Tune] - the tunes that the blue button cycles through

    Attributes (private - only used inside this class)
    --------------------------------------------------
    _state : int - the current state number (-1 before the program starts)
    _stateSince : int - the time the current state was entered, in ms (from time.ticks_ms)
    _stopping : bool - True while the program is shutting down (so exit messages are skipped)
    _countdownStart : int - the time the custom countdown began, in ms
    _countdownMs : int - the length of the custom countdown, in ms
    _lastMinutesShown : int - the "minutes left" number that is currently on the screen
    _redSince : int or None - the time the current red-button hold began (None if not held)
    _redValid : bool - True if the current red hold began in a state that allows Off Mode
    _redFired : bool - True once the current red hold has lasted RED_HOLD_MS
    _offRequested : bool - True when a finished 3-second red hold is waiting to be acted on
    _redPressState : int or None - the state that the latest red press began in
    _tuneNo : int - the number of the tune now playing, starting at 0 (-1 before the first)
    """

    def __init__(self):
        """
        Build everything DeskPet needs and connect it together.

        This creates all the devices, timers and the counter, creates the state model, registers
        the buttons, sensors, timers and custom events with it, and adds every transition. Nothing
        starts running until powerOn() is called.

        What it creates, in order
        -------------------------
        outputs : the text screen (lcd), the face screen (face), the buzzer and the sequencer.
                  The heart and music-note characters are stored on the text screen.
        inputs  : the blue, yellow, green and red buttons; the Hall sensor (foodSensor, event
                  name 'magnetic_sensor'); the distance sensor (pettingSensor, event name 'uss')
        timers  : inactivityTimer ('timer'), countdownTimer ('custom_timer'), and the
                  countdownCounter (1 to 60 minutes)
        model   : the QueuedStateModel (13 states) with all of the above registered

        Custom events added to the state model
        --------------------------------------
        tune_finished   - a tune reached its end
        red_long_press  - red was held for RED_HOLD_MS (3 seconds)
        red_short_press - red was let go before RED_HOLD_MS
        """
        Log.level = LOG_LEVEL
        self._state = -1
        self._stateSince = 0
        self._stopping = False
        self._countdownStart = 0
        self._countdownMs = 0
        self._lastMinutesShown = -1
        self._redSince = None          # when the current red-button hold began
        self._redValid = False         # did that hold begin in a state that allows Off?
        self._redFired = False
        self._offRequested = False
        self._redPressState = None     # the state red was pressed in (for release-to-act)
        self._tuneNo = -1
        self.tunes = TUNES

        # Output devices
        self.lcd = LCDDisplay(sda=TEXT_SDA, scl=TEXT_SCL, i2c_addr=TEXT_LCD_ADDR)    # text
        self.face = ExpressionDisplay(FACE_SDA, FACE_SCL, FACE_LCD_ADDR)             # expression
        self.buzzer = PassiveBuzzer(BUZZER_PIN, 'Buzzer')
        self.seq = Sequencer(self.buzzer)
        self.lcd.addShape(HEART_SLOT, HEART)
        self.lcd.addShape(NOTE_SLOT, NOTE)

        # Inputs
        self.blue = Button(BLUE_PIN, 'blue')
        self.yellow = Button(YELLOW_PIN, 'yellow')
        self.green = Button(GREEN_PIN, 'green')
        self.red = Button(RED_PIN, 'red')
        self.foodSensor = DigitalSensor(HALL_PIN, 'magnetic_sensor', lowActive=HALL_LOW_ACTIVE)
        self.pettingSensor = PettingSensor(trigger=USS_TRIGGER, echo=USS_ECHO, name='uss',
                                           lowActive=True, threshold=PET_DISTANCE_CM)

        # Timers and counter
        self.inactivityTimer = SoftwareTimer('timer')
        self.countdownTimer = SoftwareTimer('custom_timer')
        self.countdownCounter = UpDownCounter('minutes', min=1, max=60)

        # State model - register every event source first, then the transitions
        self.sm = QueuedStateModel(13, self)
        for b in (self.blue, self.yellow, self.green, self.red):
            self.sm.addButton(b)
        self.sm.addSensor(self.foodSensor)
        self.sm.addSensor(self.pettingSensor)
        self.sm.addTimer(self.inactivityTimer)
        self.sm.addTimer(self.countdownTimer)
        self.sm.addCustomEvent('tune_finished')
        self.sm.addCustomEvent('red_long_press')        # red held for 3 seconds
        self.sm.addCustomEvent('red_short_press')       # red pressed and released before 3 seconds
        self._buildTransitions()

    def _buildTransitions(self):
        """
        Add every arrow of the state diagram to the state model.

        Each arrow is added with addTransition(from state, [events that cause it], to state).
        Waiting 1 and Waiting 2 get the same exits as Idle (Tune, Timer Selection, Feeding and
        Petting). The red button works in three different ways:
          - red_short_press (red let go before 3 seconds): Sleep -> Awake, Tune -> Idle and
            Timer Selection -> Idle
          - red_press (red pushed down): Timer Running -> Idle and Timer Ended -> Idle
          - red_long_press (red held for 3 seconds): every state in HOLD_STATES -> Off Mode
        """
        t = self.sm.addTransition
        t(GREETING, ['no_event'], IDLE)

        t(IDLE, ['timer_timeout'], WAITING1)
        t(IDLE, ['blue_press'], TUNE)
        t(IDLE, ['yellow_press'], TIMER_SELECT)
        t(IDLE, ['magnetic_sensor_trip'], FEEDING)
        t(IDLE, ['uss_trip'], PETTING)

        # Waiting 1 and 2 can do everything Idle can, using the same triggers
        for waiting, nextWaiting in ((WAITING1, WAITING2), (WAITING2, SLEEP)):
            t(waiting, ['timer_timeout'], nextWaiting)
            t(waiting, ['blue_press'], TUNE)
            t(waiting, ['yellow_press'], TIMER_SELECT)
            t(waiting, ['magnetic_sensor_trip'], FEEDING)
            t(waiting, ['uss_trip'], PETTING)

        t(SLEEP, ['green_press', 'blue_press', 'yellow_press', 'uss_trip'], AWAKE)
        t(SLEEP, ['red_short_press'], AWAKE)              # red acts on release, so a hold can turn off
        t(AWAKE, ['no_event'], IDLE)
        t(FEEDING, ['no_event'], IDLE)
        t(PETTING, ['no_event'], IDLE)
        t(TUNE, ['tune_finished'], IDLE)
        t(TUNE, ['red_short_press'], IDLE)
        t(TIMER_SELECT, ['green_press'], TIMER_RUNNING)
        t(TIMER_SELECT, ['red_short_press'], IDLE)
        t(TIMER_RUNNING, ['custom_timer_timeout'], TIMER_ENDED)
        t(TIMER_RUNNING, ['red_press'], IDLE)             # cancel the running timer
        t(TIMER_ENDED, ['red_press'], IDLE)               # silence the timer-done sound
        t(OFF, ['green_press'], GREETING)

        # Holding red for 3 seconds turns DeskPet off from these states
        for state in HOLD_STATES:
            t(state, ['red_long_press'], OFF)

    # ------------------------------------------------------------------
    # Starting up
    # ------------------------------------------------------------------
    def powerOn(self):
        """
        Start DeskPet and keep it running until it is stopped (Stop in Thonny, or Ctrl-C).

        This starts the state model in the Greeting state and runs its main loop. When the loop
        ends, the state model is stopped and the buzzer is silenced.
        """
        try:
            self.sm.run(delay=0.01)
        except KeyboardInterrupt:
            pass
        finally:
            self._stopping = True
            self.sm.stop()
            self.seq.stop()
            self.buzzer.stop()

    # ------------------------------------------------------------------
    # Output helpers
    # ------------------------------------------------------------------
    def _put(self, display, row, text):
        """
        Write one centered line of text to one of the screens.

        If the screen reports an error (for example a loose wire), the error is logged and the
        program carries on instead of crashing.

        Parameters
        ----------
        display : LCDDisplay - the screen to write to (self.lcd or self.face)
        row : int - 0 for the top line, 1 for the bottom line
        text : str - the text to show; it is centered in 16 characters
        """
        try:
            display.showText(center(text), row, 0)
        except OSError as e:
            Log.e(f"Display error: {e}")

    def showExpression(self, expression):
        """
        Show a face on the face screen, centered.

        Parameters
        ----------
        expression : tuple[str, str] - (top line, bottom line) of the face, such as ('^ ^', 'U')
        """
        self._put(self.face, 0, expression[0])
        self._put(self.face, 1, expression[1])

    def showLines(self, line1, line2=''):
        """
        Show two lines of text on the text screen, each centered.

        Parameters
        ----------
        line1 : str - the text for the top line
        line2 : str - the text for the bottom line (default is empty, which blanks the line)
        """
        self._put(self.lcd, 0, line1)
        self._put(self.lcd, 1, line2)

    def showMessage(self, message):
        """
        Show a message on the text screen, centered.

        If the message is too long for one line, it carries on to the second line. It is split
        between words, never in the middle of a word (see wrap()).

        Parameters
        ----------
        message : str - the message to show
        """
        lines = wrap(message)
        self.showLines(lines[0], lines[1] if len(lines) > 1 else '')

    def _sleepMs(self, ms):
        """
        Wait for a number of milliseconds (1000 ms = 1 second), but stop early if the red button
        has been held long enough to turn DeskPet off.

        The normal time.sleep() would freeze the program and miss the red button. This method
        keeps checking the red button while it waits. If a 3-second hold finishes, the turn-off
        request stays pending and stateDo carries it out afterwards.

        Parameters
        ----------
        ms : int - how long to wait, in milliseconds

        Returns
        -------
        bool - True if the wait was cut short by a finished red hold, otherwise False
        """
        end = time.ticks_add(time.ticks_ms(), ms)
        while time.ticks_diff(end, time.ticks_ms()) > 0:
            if self._holdCheck():
                return True
            time.sleep_ms(10)
        return False

    def _holdCheck(self):
        """
        Watch the red button to see whether it has been held down for 3 seconds.

        A hold only counts if it began in a state that can be turned off (HOLD_STATES), and
        letting go early cancels it. Once the button has been held for RED_HOLD_MS, a turn-off
        request is made by setting _offRequested to True.

        This is called on every pass of the main loop (from stateDo) and also while waiting inside
        _sleepMs, so the hold is noticed even while a sound or a pause is happening.

        Returns
        -------
        bool - True while a turn-off request is waiting to be carried out
        """
        if self.red.isPressed():
            now = time.ticks_ms()
            if self._redSince is None:
                self._redSince = now
                self._redValid = self._state in HOLD_STATES
                self._redFired = False
            elif (self._redValid and not self._redFired
                  and time.ticks_diff(now, self._redSince) >= RED_HOLD_MS):
                self._redFired = True
                self._offRequested = True
        else:
            self._redSince = None
        return self._offRequested

    def _pause(self, seconds):
        """
        Wait for a number of seconds, ending early if red has been held long enough to turn
        DeskPet off. Used for the 5-second pauses in the state diagram.

        Parameters
        ----------
        seconds : int or float - how long to wait, in seconds

        Returns
        -------
        bool - True if the pause was cut short by a finished red hold, otherwise False
        """
        return self._sleepMs(seconds * 1000)

    def playSound(self, name):
        """
        Play a short sound effect and wait until it has finished (or until a red hold ends it).

        Parameters
        ----------
        name : str - the name of a sound in the SOUNDS table, such as 'greeting' or 'awake'
        """
        for (freq, ms) in SOUNDS[name]:
            self.buzzer.play(freq)           # frequency 0 stops the buzzer
            if self._sleepMs(ms):
                break
        self.buzzer.stop()

    def playTune(self, tune):
        """
        Start a tune playing in the background.

        This returns straight away. The Sequencer keeps the tune going, because stateDo calls
        its update() on every pass of the main loop.

        Parameters
        ----------
        tune : Tune - the tune to play
        """
        self.seq.start(tune.getNotes(), tune.getDurations())

    def _afterBlocking(self):
        """
        Ignore any buttons pressed while DeskPet was busy.

        Called at the end of every blocking pause (Greeting, Awake, and the exit of Feeding and
        Petting). Anything the user did during the pause meant nothing at the time, so it is
        thrown away instead of acting the moment the pause ends. It does this by emptying the
        state model's waiting line (QueuedStateModel.clearQueue).
        """
        self.sm.clearQueue()

    # ------------------------------------------------------------------
    # Tune helpers
    # ------------------------------------------------------------------
    def _showTuneScreen(self):
        """
        Show the Tune state's screens.

        The text screen says "Playing Tune <number>" with the music-note character on line 2. If
        the words are too long and carry over to line 2, the note goes right after them instead.
        The face screen shows the Tune face.
        """
        lines = wrap(f"Playing Tune {self._tuneNo + 1}")
        if len(lines) == 1:
            lines.append(NOTE_CHAR)                  # note on line 2
        else:
            lines[1] += ' ' + NOTE_CHAR              # note follows the overflow text
        self.showLines(lines[0], lines[1])
        self.showExpression(FACES[TUNE])

    def _nextTune(self):
        """
        Switch to the next tune: show its screen and start playing it.

        After the last tune it goes back to the first. A tune that is already playing is replaced.
        """
        self._tuneNo = (self._tuneNo + 1) % len(self.tunes)
        self._showTuneScreen()
        self.playTune(self.tunes[self._tuneNo])

    # ------------------------------------------------------------------
    # Timer helpers
    # ------------------------------------------------------------------
    def _minutes(self):
        """
        Return the number of minutes currently chosen for the custom timer.

        Returns
        -------
        int - a number from 1 to 60
        """
        return int(str(self.countdownCounter))

    def _incrementMinutes(self):
        """
        Add one minute to the custom timer setting and show the new amount on the text screen.

        Going past 60 wraps back around to 1. Called when yellow is pressed in Timer Selection.
        """
        if self._minutes() >= 60:
            self.countdownCounter.reset()            # wrap 60 -> 1
        self.countdownCounter.up()
        self.showMessage(plural(self._minutes(), 'minute'))

    def startCountdown(self):
        """
        Start the custom countdown for the chosen number of minutes.

        When the time is up, the timer sends the 'custom_timer_timeout' event.
        """
        self._countdownMs = self._minutes() * 60000
        self._countdownStart = time.ticks_ms()
        self._lastMinutesShown = -1
        self.countdownTimer.start(self._minutes() * 60)

    def cancelCountdown(self):
        """
        Stop the custom countdown timer so that 'custom_timer_timeout' is not sent.

        Called from stateLeft when Timer Running is left, whether the user cancelled it with
        red_press or the countdown finished by itself. It does no harm if the timer has
        already stopped.
        """
        self.countdownTimer.cancel()

    def _updateCountdownDisplay(self):
        """
        Show how many minutes are left, but only when that number has changed.

        The time left is rounded up to whole minutes, so 59 seconds left shows "1 minute left".
        Writing to the screen only when the number changes avoids needless flicker.
        """
        left = self._countdownMs - time.ticks_diff(time.ticks_ms(), self._countdownStart)
        mins = (left + 59999) // 60000 if left > 0 else 0
        if mins != self._lastMinutesShown and mins > 0:
            self._lastMinutesShown = mins
            self.showMessage(plural(mins, 'minute') + ' left')

    # ------------------------------------------------------------------
    # StateModel handler methods
    # ------------------------------------------------------------------
    def stateEntered(self, state, event):
        """
        Do the entry actions of a state. The state model calls this every time a state is entered,
        including the first time (Greeting) when the program starts.

        It also switches the distance sensor on only in the states where it means something
        (Idle, Waiting 1, Waiting 2 and Sleep).

        What happens in each state (face = face screen, text = text screen)
        -------------------------------------------------------------------
        Greeting      - happy face; text "Hello! I'm DeskPet."; greeting sound; waits 5 seconds,
                        then the no_event arrow moves on to Idle
        Idle          - neutral face; text "Let's Play!"; starts the 10-second inactivity timer
        Waiting 1     - bored face; text "DeskPet is bored."; bored sound; starts the 10-second timer
        Waiting 2     - sad face; text "DeskPet is sad."; sad sound; starts the 10-second timer
        Sleep         - sleeping face; text "DeskPet is asleep."; sleep sound
        Awake         - awake face; text "DeskPet is awake!"; awake sound; waits 5 seconds,
                        then moves on to Idle
        Feeding       - eating face; text "Yum!"; eating sound (the exit message is in stateLeft)
        Petting       - affectionate face; the text screen shows a heart; affectionate sound
                        (the exit message is in stateLeft)
        Tune          - moves to the next tune: text "Playing Tune <number>" with a music note,
                        and starts it playing in the background
        Timer Select  - sets the amount back to 1 minute and shows "1 minute"
        Timer Running - starts the countdown, plays the confirm sound, shows "<n> minutes left"
        Timer Ended   - text "Timer ended"; starts the timer-done sound, which repeats
        Off           - clears any waiting turn-off request, stops the timer and all sound,
                        clears both screens, plays the power-off sound

        Parameters
        ----------
        state : int - the state being entered (GREETING ... OFF)
        event : str - the event that caused the move into this state
        """
        self._state = state
        self._stateSince = time.ticks_ms()
        # The proximity sensor only means something where it triggers a transition
        self.pettingSensor.enabled = state in (IDLE, WAITING1, WAITING2, SLEEP)

        if state == GREETING:
            self.showExpression(FACES[GREETING])
            self.showMessage("Hello! I'm DeskPet.")
            self.playSound('greeting')
            self._pause(5)
            self._afterBlocking()

        elif state == IDLE:
            self.showExpression(FACES[IDLE])
            self.showMessage("Let's Play!")
            self.inactivityTimer.start(10)

        elif state == WAITING1:
            self.showExpression(FACES[WAITING1])
            self.showMessage("DeskPet is bored.")
            self.playSound('bored')
            self.inactivityTimer.start(10)

        elif state == WAITING2:
            self.showExpression(FACES[WAITING2])
            self.showMessage("DeskPet is sad.")
            self.playSound('sad')
            self.inactivityTimer.start(10)

        elif state == SLEEP:
            self.showExpression(FACES[SLEEP])
            self.showMessage("DeskPet is asleep.")
            self.playSound('sleep')

        elif state == AWAKE:
            self.showExpression(FACES[AWAKE])
            self.showMessage("DeskPet is awake!")
            self.playSound('awake')
            self._pause(5)
            self._afterBlocking()

        elif state == FEEDING:
            self.showExpression(FACES['feeding'])
            self.showMessage("Yum!")
            self.playSound('eating')

        elif state == PETTING:
            self.showExpression(FACES['petting'])
            self.showLines(HEART_CHAR)
            self.playSound('affectionate')

        elif state == TUNE:
            self._nextTune()

        elif state == TIMER_SELECT:
            self.countdownCounter.reset()
            self.countdownCounter.up()               # start at 1 minute
            self.showExpression(FACES[TIMER_SELECT])
            self.showMessage(plural(self._minutes(), 'minute'))

        elif state == TIMER_RUNNING:
            self.startCountdown()
            self.showExpression(FACES[TIMER_RUNNING])
            self.playSound('confirm')
            self._updateCountdownDisplay()

        elif state == TIMER_ENDED:
            self.showExpression(FACES[TIMER_ENDED])
            self.showMessage("Timer ended")
            self.seq.start(TIMER_DONE_FREQS, TIMER_DONE_DURS, loop=True)

        elif state == OFF:
            self._offRequested = False
            self.inactivityTimer.cancel()
            self.seq.stop()
            self.buzzer.stop()
            self.lcd.reset()
            self.face.reset()
            if POWER_OFF_SOUND:
                self.playSound('power_off')

    def stateLeft(self, state, event):
        """
        Do the exit actions of a state. The state model calls this every time a state is left.

        What happens when each state is left
        ------------------------------------
        Idle, Waiting 1, Waiting 2 - cancel the inactivity timer (the next state starts it again
                        if it needs it)
        Feeding       - fed face, text "DeskPet liked the food!", happy sound, 5-second pause
        Petting       - happy face, text "DeskPet is happy!", 5-second pause
        Tune          - stop the tune that is playing
        Timer Running - cancel the countdown
        Timer Ended   - stop the timer-done sound
        All other states - nothing to do

        Feeding and Petting skip their exit message when the exit was caused by red_long_press
        (turning off) or when the program is shutting down.

        Parameters
        ----------
        state : int - the state being left
        event : str - the event that caused the move out of this state
        """
        if state in (IDLE, WAITING1, WAITING2):
            self.inactivityTimer.cancel()    # the next state starts it again if it needs it

        elif state == FEEDING and not self._stopping and event != 'red_long_press':
            self.showExpression(FACES['fed'])
            self.showMessage("DeskPet liked the food!")
            self.playSound('happy')
            self._pause(5)
            self._afterBlocking()

        elif state == PETTING and not self._stopping and event != 'red_long_press':
            self.showExpression(FACES['petted'])
            self.showMessage("DeskPet is happy!")
            self._pause(5)
            self._afterBlocking()

        elif state == TUNE:
            self.seq.stop()

        elif state == TIMER_RUNNING:
            self.cancelCountdown()

        elif state == TIMER_ENDED:
            self.seq.stop()

    def stateDo(self, state):
        """
        Do the "do" activity of a state. The state model calls this once on every pass of its
        main loop (many times a second).

        What it does on each pass, in order
        -----------------------------------
        1. _holdCheck - has red been held for 3 seconds?
        2. Handle the waiting line of button and sensor events. If one of them moved DeskPet to
           a different state, this pass stops there.
        3. If a red hold finished and this state allows Off Mode, send 'red_long_press'.
        4. Do the state's own ongoing activity:
             Tune          - keep the buzzer following the tune; when the tune ends, send
                             'tune_finished' (back to Idle)
             Timer Running - update the "<n> minutes left" text when the minute changes
             Timer Ended   - keep the repeating timer-done sound going
             other states  - nothing more to do

        Parameters
        ----------
        state : int - the current state
        """
        self._holdCheck()                # has the red button been held long enough?
        self.sm.drain()                  # handle queued button / sensor events first
        if self._state != state:
            return                       # an event just moved us to another state

        if self._offRequested:
            self._offRequested = False
            if state in HOLD_STATES:
                self.sm.processEvent('red_long_press')
                return

        if state == TUNE:
            if not self.seq.update():
                self.sm.processEvent('tune_finished')
        elif state == TIMER_RUNNING:
            self._updateCountdownDisplay()
        elif state == TIMER_ENDED:
            self.seq.update()

    def stateEvent(self, state, event):
        """
        Respond to an event that has no arrow (transition) in the current state.

        The state model calls this when an event arrives and the transition table has no arrow for
        it. Events that mean nothing here are ignored by returning False.

        What it handles
        ---------------
        red_press    - remembers which state the red press began in
        red_release  - in Sleep, Tune and Timer Selection: if red was let go before 3 seconds
                       (and the press began in this same state), sends 'red_short_press'
        blue_press   - in Tune: skip to the next tune
        yellow_press - in Timer Selection: add one minute

        Parameters
        ----------
        state : int - the current state
        event : str - the event that happened

        Returns
        -------
        bool - True if the event was used here, False if it is ignored in this state
        """
        if event == 'red_press':
            self._redPressState = state            # remember where this red press began
            self._redFired = False                 # a new press - forget any earlier hold
            return True
        if event == 'red_release':
            # In Sleep, Tune and Timer Selection red acts when it is RELEASED, and only if it was
            # not held long enough to turn DeskPet off - so holding red never triggers the action.
            if (state in (SLEEP, TUNE, TIMER_SELECT) and self._redPressState == state
                    and not self._redFired):
                self._redPressState = None
                self.sm.processEvent('red_short_press')
                return True
            return False

        if state == TUNE:
            if event == 'blue_press':
                self._nextTune()                         # stop this tune, start the next
                return True
        elif state == TIMER_SELECT:
            if event == 'yellow_press':
                self._incrementMinutes()
                return True
        return False


if __name__ == "__main__":
    DeskPetController().powerOn()
