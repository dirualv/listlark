"""Is an offer written in English?"""

import re

from ..text import norm

# The most common English words: in an offer in English they are more than one word in six; in any other language,
# almost none
_COMMON_WORDS = set("the and of to with for you we our your is are be will this that as on at from have an or by "
                    "their who can".split())
_MIN_SHARE = 0.1
# For when only the title is known: words that give another language away. A mark of gender does not: companies of
# Germany also write "(m/w/d)" in English titles. The words of German jobs are found inside longer ones too
_JOB_WORDS_NOT_ENGLISH = (
    r"\b(?:ingenier\w+|desarrollador\w*|programador\w*|tecnic[oa]s?|jef[ea]|responsable|gerente|arquitect[oa]|analista"
    r"|lider|disenador\w*|especialista|consultor|encargad[oa]|producto|proyectos?|soluciones|inteligencia|agentes"
    r"|(?:enfermer|camarer|cociner|abogad|administrativ|operari)[oa]s?|medic[oa]s?(?![- ]legal)|dependient[ea]s?"
    r"|contables?|profesor\w*|vendedor\w*|auxiliar(?:es)?|recepcionistas?|comercial(?:es)?"
    r"|\w*(?:entwickler|ingenieur|leiter|schwester|pflege|arzt|lehrer|erzieher|anwalt|verkauf|berater|buchhalt|arbeiter"
    r"|angestellte|techniker|elektriker|mechaniker|fahrer|helfer|kauff?mann|kauffrau)\w*|\w+kraft"
    r"|developpeur\w*|desenvolvedor\w*|engenheir\w+)\b")
# The short ones are looked for as they are written and in lower case only (in capitals they are usually country codes),
# and not inside a name ("Aix-en-Provence") nor in the jobs of a kitchen that English says in French ("Chef de Partie")
_LINK_WORDS_NOT_ENGLISH = (r"(?<![\w-])(?:de(?! (?i:partie|rang|cuisine)\b)|del|el|los|las|y|en|con|para|por|una?"
                           r"|und|für|im|mit|zum|zur|et|des|pour|di)(?![\w-])")


def is_english(title, text):
    """With a description of 40 words or more, by the share of common English words; otherwise, by the title."""
    words = re.findall(r"[^\W\d_]+", str(text or "").lower())
    if len(words) >= 40:
        return sum(w in _COMMON_WORDS for w in words) / len(words) >= _MIN_SHARE
    return not (re.search(_JOB_WORDS_NOT_ENGLISH, norm(title)) is not None
                or re.search(_LINK_WORDS_NOT_ENGLISH, title) is not None)
