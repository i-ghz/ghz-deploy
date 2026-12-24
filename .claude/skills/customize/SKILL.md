---
name: customize
description: Tailor this dashboard for the person who runs it, such as its name, logo, colors, theme, sidebar sections, cards, figures or tracked events. Use when someone asks to change how it looks, what it shows or what it measures.
---

# Customize the dashboard

Read `AGENTS.md` at the root first. It has the map, the rules that must stay true and a recipe for each common change.

1. Ask what the person wants to see, on which page, if the request does not say it. One question is enough.
2. Take the first line of "Where to change what" that covers the request. When `customize.json` is enough, do not touch the code.
3. Follow the matching recipe.
4. Run `npm run check` and correct what it names, until it ends with "Good."
5. Start the demo, look at the changed page in dark and light and at 390 px, then show it: a screenshot if you can take one, or the address and the password "demo".

Say which files you changed. Do not commit, push or deploy unless you are asked to.
