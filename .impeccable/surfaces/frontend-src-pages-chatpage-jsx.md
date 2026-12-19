---
version: 1
slug: "frontend-src-pages-chatpage-jsx"
primary_target: "frontend/src/pages/ChatPage.jsx"
related_targets: ["frontend/src/pages/LandingPage.jsx"]
---

# Surface brief: Juris Core web app (landing + chat)

Scope: frontend/src (LandingPage, ChatPage and shared components). Mode: Operate for /chat, Persuade for /. Audience: legal researchers and engineers/recruiters, equally (PRODUCT.md). Constraints: keep all copy, routes, behaviour and tests; dark default with light theme kept; reduced motion respected. Not deployed: localhost review first.

## Direction contract

THESIS: A calm studio for legal research: the console look of a modern model playground (near-black cool greys, one clear blue, a single humanist sans) instead of the amber-on-zinc "AI startup" default this site had.

OWN-WORLD: Ground #121317, cards #18191d / #1e1f23, hairlines #2a2c31, text white / #b2bbc5 / #737987, accent blue #2e96ff (light #8ab8ff). Google Sans Flex for all text at 400/500, large headings tightly tracked; Google Sans Code for numbers and code. Solid white primary buttons and filled dark secondary buttons, 12px radius; 16-28px card radii; no gradient text, no grid backdrop. Amber only for warnings, periwinkle for "outside the Charge Book".

STORY: Visitor reads the two-tone typed headline, sees the illustrative answer card, opens the chat, asks, watches real progress, reads a cited answer. A new chat opens with the question box centred; the first question glides it to the bottom. After 10 s idle (1 s while an answer is in flight) the bar freezes into a frozen lake where small winter scenes play; hover, focus or typing melts it.

FIRST VIEWPORT: Unchanged composition: left column headline + lede + "Start researching" (white, primary) and "Read the docs"; right column product preview card; a soft blue-violet glow behind the lower hero edge.

FORM: seed: none (pinned) "change the frontend of this website by getting inspired by https://aistudio.google.com/welcome and https://aistudio.google.com/apps, specially the font and color scheme"

FINISH: "unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance"
