# Reply to the user's questions on a build's open items

The build note's `## Next` lists open items for the user under its Open line. The user answers them, or asks about
them, on the dashboard; both go to `.workbench/answers/<build note file name>` as entries:

    ## Ask YYYY-MM-DD HH:MM

    Question: <the item's first line, exactly as in the note>

    <the user's question>

Reply to every `## Ask` that has no `## Reply` for the same item after it. For each, append to the same file:

    ## Reply YYYY-MM-DD HH:MM

    Question: <the same item line, copied exactly: the dashboard matches on it>

    <the reply>

- Answer from the code, the stored data, the note's records, the cards (`workbench card <ids>`) and the docs; read and run what you need, and
  give numbers with where they come from. Plain words, a few short paragraphs; `- ` lines are bullets.
- If the user's question shows the item is badly put, say so in the reply and add the missing context to the item's
  indented detail lines in the build note. Do not change the item's first line: answers are keyed on it.
- Change nothing else: no code, no cards, no other part of the note. A thought that is really a decision goes in the reply
  as what to answer ("answer the item with: ...") so the user decides.
- End with one line in the terminal: how many questions you answered and the dashboard's link (`/#questions`).
