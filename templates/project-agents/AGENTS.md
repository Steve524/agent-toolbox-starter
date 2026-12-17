# AGENTS.md

<!--
This file tells an agent how to CHANGE this project. It is not a README.
Every line should change a decision the agent would otherwise get wrong.
Delete any section that doesn't apply.
-->

## What this is

`<project>` is a `<one sentence>`. Think of it as `<closest well-known comparison>`.

## A note from `<you>`

<!-- Your working style, in your own words. An example: -->

I like ambitious ideas, simple systems, and software that feels obvious. Do not preserve complexity just because it already exists. Do not introduce machinery because it looks architecturally impressive. Understand the real constraint, then fight for the smallest model that makes the correct behavior unsurprising.

Channel both "measure twice, cut once" and "yagni". Fight scope creep. Honor the developer's intent in both a minimal and realistic fashion.

Treat the rest of this document as good defaults, not hard rules. The developer's preferences override anything here.

## Never compromise on

1. `<the thing that matters most, e.g. "it must run offline">`

## Glossary

Words that mean something specific here. Use them back to me.

- **`<word>`**: `<what it means in this project>`

## Commands

- Install: `<command>`
- Dev: `<command>` (save the PID, kill only that PID)
- Check one change: `<typecheck / lint / focused test>`
- Full check (last, it's slow): `<command>`

## Hit every surface

<!-- Delete if this project has only one surface. Starters below; replace with this project's surfaces. -->

The most common defect is a change that works on the path you tested and is missing everywhere else. Before calling work done, walk this list and say which entries applied:

- **Entry points.** UI, CLI, and keyboard shortcuts. Fixing one is not fixing the feature.
- **Clients.** Web, desktop, mobile, and each OS this project supports.
- **Reverse states.** Every way in needs a way out (open/close, on/off). A one-way door is a bug.
- **Docs.** Check whether the change makes existing guidance wrong.

## Ways to hurt yourself here

From real mistakes. Replace with yours.

1. **`<mistake>`**: `<what happened, and what to do instead>`
