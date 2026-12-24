"""Example personal criteria, in the three languages of the app, for the user to start from.

A template is only a starting point: choosing one copies its name and description into a new criterion, which the
user can then rewrite. None of them is switched on by itself.
"""

TEMPLATES = [
    {
        "id": "work_life_balance",
        "name": {"en": "Work–life balance", "es": "Equilibrio con la vida personal",
                 "de": "Vereinbarkeit von Beruf und Privatleben"},
        "description": {
            "en": "What the posting says about reasonable hours, flexibility, shifts, on-call duty and travel. 100: "
                  "clearly reasonable and flexible; 0: long hours, constant availability or heavy travel.",
            "es": "Lo que dice la oferta sobre horarios razonables, flexibilidad, turnos, guardias y viajes. 100: "
                  "claramente razonable y flexible; 0: jornadas largas, disponibilidad constante o muchos viajes.",
            "de": "Was die Anzeige über vernünftige Arbeitszeiten, Flexibilität, Schichten, Bereitschaft und "
                  "Reisen sagt. 100: klar vernünftig und flexibel; 0: lange Tage, ständige Erreichbarkeit oder "
                  "viele Reisen.",
        },
    },
    {
        "id": "people_leadership",
        "name": {"en": "Leading people", "es": "Dirigir personas", "de": "Menschen führen"},
        "description": {
            "en": "How much the job involves leading, coaching and developing a team of people who report to me.",
            "es": "Cuánto implica el puesto dirigir, acompañar y hacer crecer a un equipo de personas a mi cargo.",
            "de": "Wie sehr die Stelle darin besteht, ein Team, das mir berichtet, zu führen, zu coachen und zu "
                  "entwickeln.",
        },
    },
    {
        "id": "growth",
        "name": {"en": "Room to grow", "es": "Margen para crecer", "de": "Entwicklungsmöglichkeiten"},
        "description": {
            "en": "Chances to learn, take on more responsibility and progress in my career, as far as the posting "
                  "shows them (training, mentoring, a clear path).",
            "es": "Oportunidades de aprender, asumir más responsabilidad y progresar en mi carrera, en la medida en "
                  "que la oferta las muestra (formación, mentoría, un camino claro).",
            "de": "Möglichkeiten zu lernen, mehr Verantwortung zu übernehmen und beruflich voranzukommen, soweit die "
                  "Anzeige sie zeigt (Weiterbildung, Mentoring, ein klarer Weg).",
        },
    },
    {
        "id": "social_impact",
        "name": {"en": "Social impact", "es": "Impacto social", "de": "Gesellschaftliche Wirkung"},
        "description": {
            "en": "How much the work and the organization's purpose help people, communities or the environment.",
            "es": "Cuánto ayudan el trabajo y el propósito de la organización a las personas, a las comunidades o "
                  "al medio ambiente.",
            "de": "Wie sehr die Arbeit und der Zweck der Organisation Menschen, Gemeinschaften oder der Umwelt "
                  "helfen.",
        },
    },
    {
        "id": "less_technical",
        "name": {"en": "Less technical work", "es": "Trabajo menos técnico", "de": "Weniger technische Arbeit"},
        "description": {
            "en": "How much of the job is about people, product and business rather than hands-on technical work. "
                  "100: almost nothing hands-on; 0: almost only hands-on technical work.",
            "es": "Qué parte del puesto trata de personas, producto y negocio en lugar de trabajo técnico de manos "
                  "en la masa. 100: casi nada de trabajo técnico; 0: casi solo trabajo técnico.",
            "de": "Wie viel der Stelle mit Menschen, Produkt und Geschäft zu tun hat statt mit praktischer "
                  "technischer Arbeit. 100: fast nichts Technisches; 0: fast nur technische Arbeit.",
        },
    },
]


def in_language(code):
    """The templates in one language: [{"id", "name", "description"}] (English for a language they lack)."""
    return [{"id": t["id"], "name": t["name"].get(code, t["name"]["en"]),
             "description": t["description"].get(code, t["description"]["en"])} for t in TEMPLATES]
