"""The local server: it shows the page and answers its requests, on this computer only.

    app.py               starting and stopping: the only address it ever listens on is 127.0.0.1
    security.py          who may ask: the app's own page, and nobody else
    handler.py           one request: the checks, the routes of the page and of the extensions, the answer
    static.py            the files of the page, the data it starts with, and the headers every answer carries
    api_v1.py            what the page asks, route by route, and the data it starts with: English names, no sentences
    api_ai_v1.py         the routes of the AI: the engine, the CV, the profile, the searches, the meters, the batches
    api_settings_v1.py   those of the settings page and the welcome guide
    api_schedule_v1.py   those of the automatic sync that are not its settings
    api_replies_v1.py    those of the employers' replies
    api_service_v1.py    the one that ends a server which runs in the background
    payloads_v1.py       the shape of the answers: codes with their details, for a page in any language

The server holds private data (applications, notes, the profile) and can start work that costs money (searches, AI
assessments), so the rules in `security` come before everything else: a page from another site, an HTML file opened
from disk or a name that has been pointed at this computer must not be able to read anything or trigger anything.
"""
