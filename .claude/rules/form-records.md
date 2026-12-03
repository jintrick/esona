---
paths:
  - "app/forms/**"
  - "app/doctype/**"
  - "app/store.py"
  - "app/importer.py"
  - "app/main.py"
  - "app/db/**"
  - "sql/**"
---

# A saved form is a record

- A saved form is a record of the moment it was saved. Values imported from i-MEDIC are read when a new form is opened (before its first save), saved together with the staff's input, and never re-read from i-MEDIC when the saved form is reopened, edited, printed or listed.
- "The latest data" in AGENTS.md 2.1-6 means the latest at the moment of import. It never means refreshing a saved form.
- When a form is about a dated event (an admission, a hospital visit), import the values that were valid on that event's date, not today's (for example, the care level of the certification whose period covers the admission date).
- When importing as of a base date, use only records that themselves were written (evaluated, implemented or created) on or before that date. A record written after the base date must not supply facts about earlier days, even if the facts are dated before the base date.
- A date that i-MEDIC does not record (for example, the end of a hospital stay) is left empty (NULL) on the form. Do not fill it with another date that merely relates to it.
