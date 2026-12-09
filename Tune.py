"""
# Tune.py
# The Tune class from the DeskPet class diagram, plus three short happy tunes.
# Every tune lasts exactly 10 seconds.
#
# A tune is stored as two lists of the same length:
#   frequencies - the pitch of each step in Hz (0 means silence, a rest)
#   durationsMs - how long each step lasts, in milliseconds (1000 ms = 1 second)
#
# What is in this file
#   Tune     - the class that holds one named tune (its title, notes and lengths)
#   _build() - turns an easy-to-read melody (note names and lengths) into a 10-second Tune
#   TUNES    - the list of three tunes that DeskPetController lets you cycle through
"""

from Buzzer import tones


class Tune:
    """
    One named tune, stored as two lists: the pitch of each step and the length of each step.

    How DeskPet uses it
    -------------------
    DeskPetController keeps a list of Tune objects and plays one at a time through the
    Sequencer. The two lists always have the same length. Step number i plays the pitch
    getNotes()[i] for getDurations()[i] milliseconds.

    Attributes
    ----------
    _title : str - the tune's name
    _frequencies : list[int] - the pitch of every step in Hz; 0 means silence
    _durationsMs : list[int] - the length of every step in milliseconds
    """

    def __init__(self, title, frequencies, durationsMs):
        """
        Create a tune from a title and two lists of the same length.

        Parameters
        ----------
        title : str - the name of the tune
        frequencies : list[int] - the pitch of each step in Hz (0 = rest)
        durationsMs : list[int] - how long each step lasts, in milliseconds
        """
        self._title = title
        self._frequencies = frequencies
        self._durationsMs = durationsMs

    def getTitle(self) -> str:
        """
        Return the tune's name.

        Returns
        -------
        str - the title this tune was created with
        """
        return self._title

    def getNotes(self) -> list:
        """
        Return the pitch of every step of the tune.

        Returns
        -------
        list[int] - the pitches in Hz, in the order they are played; 0 is a rest (silence)
        """
        return self._frequencies

    def getDurations(self) -> list:
        """
        Return the length of every step of the tune.

        Returns
        -------
        list[int] - the lengths in milliseconds, in the same order as getNotes()
        """
        return self._durationsMs


def _build(title, melody, total_ms=10000, gap_ms=30):
    """
    Turn an easy-to-read melody into a Tune that lasts exactly total_ms milliseconds.

    The melody is a list of (note name, length) pairs. For example,
    [('C5', 2), ('R', 1)] means "play C5 for 2 units, then rest for 1 unit". A unit is just a
    relative length - how many milliseconds one unit lasts is worked out from total_ms, so
    every tune fills the same amount of time no matter how many notes it has. A tiny silent
    gap is added after every note so that two of the same note in a row are heard as two
    separate notes.

    Parameters
    ----------
    title : str - the name for the finished Tune
    melody : list[tuple[str, int]] - (note name, length in units) pairs. Note names are the
        keys of Buzzer.tones, such as 'C5' or 'F#5'. The name 'R' means a rest (silence).
    total_ms : int - the exact length of the finished tune in ms (default 10000, which is 10 s)
    gap_ms : int - the silent gap at the end of each note, in ms (default 30)

    Returns
    -------
    Tune - a tune whose step lengths add up to exactly total_ms
    """

    units = 0
    for (_, u) in melody:
        units += u
    unit_ms = total_ms // units

    freqs = []
    durs = []
    for (name, u) in melody:
        d = u * unit_ms
        freqs.append(0 if name == 'R' else tones[name])    # look up the pitch; 'R' (rest) = 0 = silence
        durs.append(d - gap_ms)
        freqs.append(0)
        durs.append(gap_ms)

    # total_ms may not divide evenly into units, so a few milliseconds can be left over.
    # Add them to the last step so the whole tune is exactly total_ms long.
    durs[-1] += total_ms - unit_ms * units
    return Tune(title, freqs, durs)


# Tune 1 - "Bouncy Waltz" (original). A waltz (3 beats per bar): 8 bars of 6 units each.
# One unit = one eighth note. 'R' means a rest (silence).
_WALTZ = [
    ('D6', 3), ('B5', 1), ('G5', 2),      # bar 1
    ('A5', 3), ('G5', 1), ('F#5', 2),     # bar 2
    ('G5', 2), ('B5', 2), ('D6', 2),      # bar 3
    ('A5', 4), ('R', 2),                  # bar 4 - a short rest in the middle of the tune
    ('E6', 3), ('D6', 1), ('C6', 2),      # bar 5
    ('B5', 3), ('C6', 1), ('D6', 2),      # bar 6
    ('C6', 2), ('A5', 2), ('F#5', 2),     # bar 7
    ('G5', 6),                            # bar 8 - ends on the note the tune started around (G)
]

# Tune 2 - "Sunny Skip" (original). One unit = one beat.
_SKIP = [
    ('C5', 1), ('E5', 1), ('G5', 1), ('E5', 1),
    ('C5', 1), ('E5', 1), ('G5', 2),
    ('A5', 1), ('G5', 1), ('F5', 1), ('E5', 1),
    ('D5', 1), ('F5', 1), ('E5', 2),
    ('G5', 1), ('A5', 1), ('B5', 1), ('C6', 1),
    ('G5', 1), ('C6', 3),
]

# Tune 3 - "Happy Hop" (original). One unit = one eighth note.
_HOP = [
    ('C5', 1), ('C5', 1), ('G5', 2), ('A5', 2), ('G5', 2),
    ('F5', 1), ('F5', 1), ('E5', 2), ('E5', 1), ('D5', 1), ('C5', 2),
    ('D5', 1), ('D5', 1), ('E5', 2), ('F5', 2), ('E5', 2),
    ('D5', 2), ('G5', 2), ('F5', 2), ('D5', 2),
    ('C5', 1), ('E5', 1), ('G5', 1), ('C6', 1), ('C6', 4),
]

TUNES = [
    _build('Bouncy Waltz', _WALTZ),
    _build('Sunny Skip', _SKIP),
    _build('Happy Hop', _HOP),
]
