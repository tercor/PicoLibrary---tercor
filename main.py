"""
main.py - entry point for the CRM browser on the Raspberry Pi Pico 2W
"""

from Log import *
from CRMController import CRMController

Log.name = 'CRM'

if __name__ == '__main__':
    controller = CRMController()
    controller.run()
