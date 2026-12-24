"""Job offers: recognising their links, reading them on each site and deciding what to show.

    links      is this address a job offer of a known site? which one?
    location   does the offer fit where the user wants to work?
    places     the countries it knows, and the rules for `location` made from a few simple choices of the user
    language   is it written in English?
    roles      which target roles does a title belong to?
    dedupe     the same offer found on a job portal and on the company's own site
    readers    what each site says about an offer
    reader     read one posting from any address
    logos      company logos
"""
