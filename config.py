"""
config.py - all the settings for the CRM Pico project in one place.
Edit the WiFi values before running.
"""

# ---- WiFi ----------------------------------------------------------------
WIFI_SSID = 'YOUR_WIFI_NAME'
WIFI_PASSWORD = 'YOUR_WIFI_PASSWORD'      # use None for an open network

# ---- Web service ---------------------------------------------------------
API_BASE = 'https://iacademy.oracle.com/ords/ism6106/customer'
VERSION_URL = API_BASE + '/version'
CUSTOMERS_URL = API_BASE + '/get_customers'
CONTACTS_URL = API_BASE + '/get_contacts/'        # + customer id
ACTIVITIES_URL = API_BASE + '/get_activities/'    # + customer id
MAX_PAGES = 20                                    # safety limit when following 'hasMore'

# ---- Hardware (GP numbers) ----------------------------------------------
LCD_SDA = 0
LCD_SCL = 1
LIGHTSTRIP_PIN = 2
LIGHTSTRIP_LEDS = 16          # set to the real number of LEDs on your strip/ring
LIGHTSTRIP_BRIGHTNESS = 0.5
BUZZER_PIN = 16
BLUE_PIN = 10                 # previous (customer / contact / activity)
GREEN_PIN = 13                # next (customer / contact / activity)
RED_PIN = 14                  # contacts (from the customers view)
YELLOW_PIN = 15               # activities (from customers); back to customers (from a sub-view)
BUTTONS_ACTIVE_LOW = True     # True = button connects the pin to GND when pressed

# ---- Behaviour -----------------------------------------------------------
BEEP_TONE = 440               # one note (A4) played on every button press
BEEP_MS = 100
LOOP_DELAY = 0.05             # StateModel.run delay (seconds)
