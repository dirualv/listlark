"""The automatic sync: a sync at the times the user chooses, and a notice when good offers arrive.

    settings    the `schedule` settings, checked, and when they say it runs, by the clock of this computer
    runner      one scheduled run (the same sync as the page's button, then the AI meters, then the notice), and the
                clock that starts it while Listlark is open
    state       what the runs leave noted down (`schedule.json` in the state folder)
    notice      how many of the new offers the user would see in the page's list, and how many of them fit well
    notify      the notice of the operating system (on macOS, shown by a small app of Listlark's own)
    trigger     the key and the call with which the macOS job asks the server for a scheduled run
    job         keeping the macOS job in step with the settings

How it runs (`runner.how_it_runs`):

- "service": macOS with the background service installed for this data folder. A second launchd job
  (`local.listlark.schedule`, see `listlark.service_macos`) runs `python3 -m listlark scheduled-sync` at the chosen
  times; that command asks the server (which launchd starts on demand) for the run, with a key only the user can
  read, and ends. launchd runs a missed time once when the computer wakes. On Linux and Windows, a server that
  starts by itself when the user logs in (`listlark.service_login`): it is always there, so its own clock does.
- "while_open": anywhere else, a clock inside the running server starts it at the chosen times, and once at start if
  the latest time of the day was missed.
- "unavailable": neither (the macOS job could not be set up, or this server runs without its clock).

The page's own "Sync" button is not affected by any of this.
"""
