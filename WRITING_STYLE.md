# SEAP writing style guide

Write all SEAP repository text in English. This includes instructions, prompts, examples, code comments and release notes. A project can choose another language for conversations and task cards without changing the language of SEAP itself.

## Name the change

Use sentence case. Give each heading one purpose: name a problem, describe an outcome or tell the reader what to do. Skip the heading when a sentence is enough.

Do not assemble a heading from a date, a product name, a version and a status. Avoid slash-separated labels and parenthetical status notes. Keep dates in the entry and mention versions where compatibility matters. Keep the version headings required by the [changelog](CHANGELOG.md).

For example, use **Why QA saved a file outside its workspace** for an investigation and **Use absolute paths for test output** for the resulting instruction.

## Explain what happened

Start with the outcome. Name the person or component responsible for the action. If work stopped, say what prevented it, who can resolve it and what would allow work to resume.

Instead of “Coordination is pending,” write “QA sent the request. The coordinator has not accepted it yet.” Keep exact status names when readers need them to find a record or run a command.

## Match each claim to evidence

Distinguish a code change from a deployment and a test run from a production result. Say what the check established and what it did not cover. For example: “The loader read the manifest. We have not started the application.”

Put commands, paths and checksums beside the steps that need them. Leave private machine details out of shared examples. Follow the [Markdown conventions](CONTRIBUTING.md#markdown).

## Edit before publishing

Read the headings on their own. Replace any that could describe an unrelated change. Cut repeated summaries, praise and filler. Ask a question only when the reader has a decision to make.
