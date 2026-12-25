# Decisions the script leaves to you

## Judging a document (gate, `decided_by: you`)

Read the document, not only its summary. Approve when all of these hold:

- It answers the approved input, and adds no feature nobody asked for.
- It does not contradict a document approved earlier.
- Its open questions can wait. One that changes scope, cost, legal duties or
  personal data goes to the user, even in auto mode.

Otherwise reject it with specific notes. After two rejections of the same
document, ask the user.

At the `schedule` gate, open `.bmad/schedule.md` for the user with
`cmux markdown open`; it shows the graph and follows every change. Tell them the
pods with their builder and reviewer, the longest chain, what a second lane would
save, and every gap. A script has already checked it for loops and missing
stories, so judge what a script cannot:

- Is a dependency missing? Look for stories that use the same table, API or
  component without a line between them.
- Does the story that fixes a contract come before both sides of it? A gap here
  needs a new story from the role that owns the stories; then `RUN redo schedule`.
- Are lanes worth it? The table shows the size points for one, two or three
  stories at once. Offer `RUN approve schedule --lanes 2` when that saves a good
  part, and stay with one when it does not. Every lane uses the subscriptions
  faster and asks more questions.
- `RUN reject schedule` with the user's words changes pods, order or engines.

At the `direction` gate, look at the disagreements first. Three agents that
agree on everything probably shared an assumption, so ask what would prove it
wrong.

## Permission dialogs

The report shows the full question. `RUN answer <turn> once` always picks the
one-time option and never "always allow".

- **Approve:** reading, editing and testing inside the project, installing
  dependencies the project already declares, local commits.
- **Ask the user:** writing outside the project, new dependencies, unknown
  network hosts, anything you do not understand.
- **Deny** when there is a clearly better way. The agent is told to continue
  without the command.

Claude Code also shows its requests in cmux's Feed, so the user may answer
first. "No open dialog" then means it is already settled.

## When a story does not go through

The script has done this before it asks you:

- An agent that stopped early was reminded once.
- A blocked or crashed build went to another vendor, or to the same one at a
  higher effort. It never repeats an identical attempt.
- Each failed attempt is kept on a branch named `bmad-run/attempt-<story>-<n>`.
- A failed reviewer was replaced once.

So a `decide` means the story itself needs a look. Read the last result and pick:

- **The story is unclear or contradicts the design:** ask the role that owns the
  document to correct it, then `RUN redo <story>`.
- **The model lacked information:** `RUN redo <story>` with it on stdin.
- **Review wants changes after the last round:** compare the findings with the
  builder's answers. If what remains is taste, `RUN approve done:<story>`. If it
  is a real defect, `RUN redo <story>` and name it.
- **The full test run keeps failing, or the conflict comes back:** read the log.
  If two stories contradict each other, the plan is wrong: ask the architect,
  then `RUN redo <story>` with the decision.
- **It is not needed now:** `RUN skip <story>`. Tell the user. Stories that need
  it cannot start; you are asked about them when nothing else is left.

With an approved schedule, a stuck story holds up only the stories that need it.
Its unfinished work moves to its own branch before the next one starts.

## User interface stories

A reviewer cannot see the screen. Before the review of a story that changes one,
take pictures with the cmux skill's `capture` script and send the paths with
`RUN message dev reviewer "Screens: <paths>"`, using the names from `RUN status`. If the app needs a sign-in, use
that skill's `wait-user`; never ask for a password.

## Changes in the middle of a run

Tell the owner of the affected document through `RUN dispatch <role>`, let them
update it, then show the user the difference before any story uses it. Finish or
`skip` the story in progress first. If the change adds, removes or reorders
stories, run `RUN redo schedule` as well.
