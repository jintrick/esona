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
