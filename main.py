"""
# main.py
# The Pico runs a file named main.py automatically every time it is powered on.
# All this file does is create the DeskPet and start it. The real work is in DeskPet.py.
#
# This file has no classes or methods of its own. It uses:
#   DeskPetController (from DeskPet.py) - the main DeskPet class
#   powerOn()                           - starts DeskPet; it keeps running until you press
#                                         Stop in Thonny (or Ctrl-C)
"""

from DeskPet import DeskPetController

DeskPetController().powerOn()
