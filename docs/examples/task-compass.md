# Task routing example

| Task domain         | Required         | Main Implementation area | Tags               | Paths                 | Depends       | Resources |
| ------------------- | ---------------- | ------------------------ | ------------------ | --------------------- | ------------- | --------- |
| Record import       | Input format     | Importer                 | import             | src/Import, src/Input |               |           |
| Record export       | Output format    | Exporter                 | export             | src/Export            |               |           |
| Import validation   | Validation rules | Record validator         | import, validation | src/Validation        | Record import | test-db   |
| Unclassified change | Project index    | To be determined         |                    |                       |               |           |
