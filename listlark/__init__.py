"""Listlark: a private, local organizer for your job search.

Everything runs on your own computer, and nothing is sent anywhere until you ask for it (a sync looks for offers in the
job sources that are switched on, and reading a posting opens its page), except that the browser loads the logos the
page shows from the sites of the jobs and the companies. The public job boards of companies are the only source
switched on from the start; every other source, and the AI engine, stay off until you switch them on.
"""

import os

__version__ = "0.1.0"

# What Python is called in the commands the user is told to type in a terminal
PYTHON = "py" if os.name == "nt" else "python3"
