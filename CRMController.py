"""
CRMController.py
The hub of the CRM browser. It owns the network, LCD, buttons, light strip,
buzzer and the state model, and it is the StateModel's handler.

States:  0 = customers view, 1 = contacts view, 2 = activities view

Buttons (event names are <button name>_press):
    red    'contacts'   : customers -> contacts view, does nothing in the other views
    yellow 'activities' : customers -> activities view,
                          contacts/activities -> back to customers
    green  'next'       : next customer / contact / activity
    blue   'previous'   : previous customer / contact / activity (all three views)

IMPORTANT - interrupt context:
Button callbacks run inside a hardware interrupt, and StateModel calls
stateEntered / stateEvent directly from them. Network calls, LCD writes,
light strip writes and sleeps must NOT run there. So stateEntered / stateEvent
only put a small work item on a queue, and stateDo (called from the main loop
by StateModel.run) does the real work (loadContacts, showContacts, ...).
"""

import gc
from machine import disable_irq, enable_irq

from Log import *
from Net import Net
from Displays import LCDDisplay
from Button import Button
from Buzzer import PassiveBuzzer
from LightStrip import LightStrip
from Lights import RED, GREEN, BLACK
from StateModel import StateModel
import config

# State numbers
CUSTOMERS_STATE = 0
CONTACTS_STATE = 1
ACTIVITIES_STATE = 2

# Work item names for the queue
_BEEP = 'beep'
_ENTER = 'enter'
_NEXT = 'next'
_PREV = 'prev'
_MAX_QUEUE = 16


# ------------------------------------------------------------------ helpers
def _clean(value, default=''):
    """Make any JSON value safe for a 16x2 HD44780 LCD (printable ASCII only)."""
    if value is None:
        return default
    out = ''
    for ch in str(value):
        o = ord(ch)
        if o < 32:
            out += ' '
        elif o > 126:
            out += '?'
        else:
            out += ch
    return out

def _line(text):
    """Exactly 16 characters: truncated or padded with spaces."""
    return (text + ' ' * 16)[:16]

def _screen(line1, line2=''):
    """
    Both LCD rows as ONE 32 character string. LcdApi wraps to row 2 after
    16 characters, so a single showText(text, 0, 0) fills the whole screen and
    overwrites whatever was there (no clear() flicker).
    """
    return _line(line1) + _line(line2)

# Map raw JSON items to the small dicts we keep in memory
def _toCustomer(raw):
    return {'id': raw.get('id'),
            'name': raw.get('customer_name'),
            'category': raw.get('category')}

def _toContact(raw):
    return {'id': raw.get('id'),
            'name': raw.get('name') or raw.get('contact_name'),
            'title': raw.get('title'),
            'company': raw.get('company'),
            'phone': raw.get('phone'),
            'type': raw.get('contact_type')}

def _toActivity(raw):
    return {'id': raw.get('id'),
            'name': raw.get('name'),
            'type': raw.get('activity_type'),
            'description': raw.get('description'),
            'date': raw.get('activity_date'),
            'owner': raw.get('owner'),
            'location': raw.get('location')}


class CRMController:

    def __init__(self):
        Log.i('CRMController: constructor')
        self._customers = []
        self._contacts = []
        self._activities = []
        self._currentCustomerIndex = 0
        self._currentContactIndex = 0
        self._currentActivityIndex = 0

        self._net = Net()
        self._display = LCDDisplay(sda=config.LCD_SDA, scl=config.LCD_SCL)
        self._lightStrip = LightStrip(pin=config.LIGHTSTRIP_PIN, name='Lightstrip',
                                      numleds=config.LIGHTSTRIP_LEDS,
                                      brightness=config.LIGHTSTRIP_BRIGHTNESS)
        self._buzzer = PassiveBuzzer(config.BUZZER_PIN, 'Buzzer')

        # Buttons are created WITHOUT a handler here. They are handed to the
        # StateModel (which installs itself as handler) in run(), once the
        # model is ready - so a press during WiFi connect cannot hit a model
        # that has not started.
        low = config.BUTTONS_ACTIVE_LOW
        self._buttons = [
            Button(config.RED_PIN, 'contacts', lowActive=low),
            Button(config.GREEN_PIN, 'next', lowActive=low),
            Button(config.BLUE_PIN, 'previous', lowActive=low),
            Button(config.YELLOW_PIN, 'activities', lowActive=low),
        ]
        self._stateModel = StateModel(3, self)

        self._pending = []                 # work queue filled in IRQ, drained by stateDo
        self._viewState = CUSTOMERS_STATE  # which view the screen currently shows
        self._stripColor = None            # cache so we only write the strip on change

    # ------------------------------------------------------------ main flow
    def run(self):
        """Follows Sequence B: steps 1-7, then hands over to the StateModel."""
        try:
            # 1: connect(ssid, password)
            self._net.connect(config.WIFI_SSID, config.WIFI_PASSWORD)
            # 2: getLocalIp()
            Log.i(f'CRMController: IP address {self._net.getLocalIp()}')
            # 3: getJson(versionURL)
            version = self._net.getJson(config.VERSION_URL)
            if version is None:
                self._showError('API unreachable', 'Check network')
                return
            Log.i(f'CRMController: API version {version}')
            # 4/5: loadCustomers() -> getJson(customersURL)
            if not self.loadCustomers():
                self._showError('Load failed', 'No customers')
                return
            # 6/7: showCustomer() -> showText(customerName, 0, 0)
            self.showCustomer()
            # 8...: button presses are now handled by the state model
            self._setupStateModel()
            self._stateModel.run(config.LOOP_DELAY)      # blocks until stop()
        except RuntimeError as e:                        # Net.connect failure
            Log.e(f'CRMController: {e}')
            self._showError('WiFi failed', 'Check settings')
        except KeyboardInterrupt:
            Log.i('CRMController: interrupted by user')
        finally:
            self.stop()

    def stop(self):
        """Stop the model (removes button IRQs) and turn everything off."""
        Log.i('CRMController: stop')
        self._stateModel.stop()
        self._buzzer.stop()
        self._lightStrip.off()
        self._net.disconnect()

    def _setupStateModel(self):
        sm = self._stateModel
        for b in self._buttons:
            sm.addButton(b)             # registers <name>_press / <name>_release events
        # Red ('contacts') opens the contacts view from the customers view
        sm.addTransition(CUSTOMERS_STATE, ['contacts_press'], CONTACTS_STATE)
        # Yellow ('activities') opens the activities view, and goes back to the
        # customers view from either sub-view
        sm.addTransition(CUSTOMERS_STATE, ['activities_press'], ACTIVITIES_STATE)
        sm.addTransition(CONTACTS_STATE, ['activities_press'], CUSTOMERS_STATE)
        sm.addTransition(ACTIVITIES_STATE, ['activities_press'], CUSTOMERS_STATE)
        # next / previous (and red inside the sub-views) are in-state events

    # ---------------------------------------------------------- data loading
    def _fetchAll(self, url, mapper):
        """
        GET a list endpoint and follow ORDS paging ('hasMore') so we get every
        row, not just the first 25. Returns a list, or None if the first
        request failed.
        """
        results = []
        offset = 0
        for _ in range(config.MAX_PAGES):
            pageUrl = url
            if offset > 0:
                pageUrl = url + ('&' if '?' in url else '?') + f'offset={offset}'
            gc.collect()
            data = self._net.getJson(pageUrl)
            if data is None:
                if results:
                    Log.w(f'CRMController: page at offset {offset} failed - keeping what we have')
                    return results
                return None
            if isinstance(data, list):
                items, more = data, False
            else:
                items, more = data.get('items') or [], data.get('hasMore', False)
            for raw in items:
                results.append(mapper(raw))
            if not more or not items:
                break
            offset = data.get('offset', offset) + data.get('count', len(items))
        gc.collect()
        return results

    def loadCustomers(self):
        """Load every customer (the only data fetched at start-up)."""
        Log.i('CRMController: loading customers')
        result = self._fetchAll(config.CUSTOMERS_URL, _toCustomer)
        if not result:
            return False
        self._customers = result
        self._currentCustomerIndex = 0
        return True

    def loadContacts(self, customerId):
        """Load the contacts of one customer - only called on a Contacts press."""
        Log.i(f'CRMController: loading contacts for customer {customerId}')
        self._contacts = []
        self._currentContactIndex = 0
        result = self._fetchAll(config.CONTACTS_URL + str(customerId), _toContact)
        if result is None:
            return False
        self._contacts = result
        return True

    def loadActivities(self, customerId):
        """Load the activities of one customer - only called on an Activities press."""
        Log.i(f'CRMController: loading activities for customer {customerId}')
        self._activities = []
        self._currentActivityIndex = 0
        result = self._fetchAll(config.ACTIVITIES_URL + str(customerId), _toActivity)
        if result is None:
            return False
        self._activities = result
        return True

    def loadAllCustomerData(self):
        """
        In the class diagram. Loads contacts AND activities for the current
        customer. NOT used by the normal flow, because the requirements say
        contacts/activities are only fetched when their own button is pressed.
        """
        cid = self._customers[self._currentCustomerIndex]['id']
        return self.loadContacts(cid) and self.loadActivities(cid)

    # ---------------------------------------------------------- display
    def _setStrip(self, color):
        if color == self._stripColor:
            return
        self._stripColor = color
        if color == BLACK:
            self._lightStrip.off()
        else:
            self._lightStrip.setColor(color)

    def _showError(self, line1, line2=''):
        try:
            self._display.showText(_screen(line1, line2), 0, 0)
        except Exception as e:
            Log.e(f'CRMController: could not show error: {e}')

    def showCustomer(self):
        n = len(self._customers)
        if n == 0:
            return
        c = self._customers[self._currentCustomerIndex]
        line2 = f'{self._currentCustomerIndex + 1}/{n} {_clean(c["category"])}'
        self._display.showText(_screen(_clean(c['name']), line2), 0, 0)
        self._setStrip(BLACK)           # strip is only used in the other two views

    def showContacts(self):
        n = len(self._contacts)
        if n == 0:
            cust = self._customers[self._currentCustomerIndex]
            self._display.showText(_screen('No contacts', _clean(cust['name'])), 0, 0)
            self._setStrip(RED)
            return
        c = self._contacts[self._currentContactIndex]
        detail = _clean(c['title'] or c['type'] or c['company'])
        line2 = f'{self._currentContactIndex + 1}/{n} {detail}'
        self._display.showText(_screen(_clean(c['name'], '?'), line2), 0, 0)
        self._setStrip(GREEN)

    def showActivities(self):
        n = len(self._activities)
        if n == 0:
            cust = self._customers[self._currentCustomerIndex]
            self._display.showText(_screen('No activities', _clean(cust['name'])), 0, 0)
            self._setStrip(RED)
            return
        a = self._activities[self._currentActivityIndex]
        line2 = f'{self._currentActivityIndex + 1}/{n} {_clean(a["type"])}'
        self._display.showText(_screen(_clean(a['name'], '?'), line2), 0, 0)
        self._setStrip(GREEN)

    # ------------------------------------------------ StateModel handler API
    # stateEntered / stateLeft / stateEvent run in INTERRUPT context (from the
    # button IRQ). They must stay tiny: just queue work for stateDo.

    def _enqueue(self, *item):
        if len(self._pending) < _MAX_QUEUE:
            self._pending.append(item)

    def _dequeue(self):
        irq = disable_irq()
        try:
            item = self._pending.pop(0) if self._pending else None
        finally:
            enable_irq(irq)
        return item

    def stateEntered(self, state, event):
        if event == 'no_event':
            # Model start-up: the customer was already shown in run() (step 6/7)
            return
        # Entered by a button press (contacts_press / activities_press)
        self._enqueue(_BEEP)
        self._enqueue(_ENTER, state)

    def stateLeft(self, state, event):
        Log.i(f'CRMController: left state {state} on {event}')

    def stateEvent(self, state, event):
        """In-state events: next / previous, plus yellow inside the sub-views."""
        if not event.endswith('_press'):
            return False                        # releases are ignored
        self._enqueue(_BEEP)                    # any button press beeps
        if event == 'next_press':
            self._enqueue(_NEXT, state)
        elif event == 'previous_press':
            self._enqueue(_PREV, state)
        # anything else (red inside contacts/activities view) just beeps
        return True

    def stateDo(self, state):
        """Called every loop by StateModel.run - this is where the real work happens."""
        while True:
            item = self._dequeue()
            if item is None:
                break
            try:
                self._handleItem(item)
            except Exception as e:
                Log.e(f'CRMController: error handling {item}: {e}')
                self._showError('Error', _clean(e))

    def _handleItem(self, item):
        action = item[0]
        if action == _BEEP:
            self._buzzer.beep(config.BEEP_TONE, config.BEEP_MS)
        elif action == _ENTER:
            self._enterView(item[1])
        elif action == _NEXT:
            self._step(item[1], 1)
        elif action == _PREV:
            self._step(item[1], -1)

    def _enterView(self, state):
        self._viewState = state
        if state == CUSTOMERS_STATE:
            self.showCustomer()                  # same customer as when we left
        elif state == CONTACTS_STATE:
            cid = self._customers[self._currentCustomerIndex]['id']
            if self.loadContacts(cid):           # 8.1.2.1 / 8.1.2.2 / 8.1.2.3
                self.showContacts()              # 8.1.2.4 / 8.1.2.5
            else:
                self._showError('Contacts error', 'Check network')
                self._setStrip(RED)
        elif state == ACTIVITIES_STATE:
            cid = self._customers[self._currentCustomerIndex]['id']
            if self.loadActivities(cid):         # 9.1 / 9.2 / 9.3
                self.showActivities()            # 9.4 / 9.5
            else:
                self._showError('Activity error', 'Check network')
                self._setStrip(RED)

    def _step(self, state, delta):
        # Ignore presses queued for a view we have already left
        if state != self._viewState:
            return
        if state == CUSTOMERS_STATE:
            n = len(self._customers)
            if n:
                self._currentCustomerIndex = (self._currentCustomerIndex + delta) % n
                self.showCustomer()
        elif state == CONTACTS_STATE:
            n = len(self._contacts)
            if n:
                self._currentContactIndex = (self._currentContactIndex + delta) % n
                self.showContacts()
        elif state == ACTIVITIES_STATE:
            n = len(self._activities)
            if n:
                self._currentActivityIndex = (self._currentActivityIndex + delta) % n
                self.showActivities()
