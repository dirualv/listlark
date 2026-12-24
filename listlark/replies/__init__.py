"""Replies of employers: the mails that answer the user's applications, read by the AI engine at every sync.

When it is switched on (`replies.enabled`), every sync ends by opening the mailboxes the user chose (the one of the
job alerts, one of their own of any provider, or both: see `mailbox`) without changing anything in them, and looking
at what has arrived since the last time.
Only the mails that name the company of an application still open (sent, or with an interview) are kept, and only
those are handed to the AI engine, with the applications they could be about (`question`). What it says is kept in
the state folder (`runner`): an invitation to an interview (with its day and time, when the mail fixes them), one
that is called off, or a rejection, and which application it is about. The page then brings its applications up to
date and tells the user, who can undo it; the server never writes the applications itself.

    mails       what a mail that may be a reply looks like: its text, its calendar invitation, the companies it names
    mailbox     which mailboxes are read, and reading them
    providers   the mail providers most people use: the server of an address, and what each asks for
    question    what the AI is asked, and what is kept of its answer
    runner      a reading in the background, one at a time, and what it found
"""
