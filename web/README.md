# The page

This is what people see, on a phone or a computer. There's no framework and no build step.

<p><img src="sample-chat.png" width="560" alt="A sample chat. Under the first reply, two grey lines say what went on the list. Under the second, a red line says the lists didn't change."></p>

| File | What it does |
| --- | --- |
| [`index.html`](index.html) | The whole page: the chat, the sign-in button, and the receipts under each reply. |
| [`sw.js`](sw.js) | Lets the page open without a connection. It keeps a copy of the page and its icons, and never anything from the chat. |
| [`manifest.webmanifest`](manifest.webmanifest), [`icons/`](icons/) | The name and the icon on a home screen. |
| [`sample-chat.png`](sample-chat.png) | The picture above. The replies in it are scripted, and the receipts are the app's own. |

[`app.py`](../app.py) serves the page and answers its three questions: is sign-in on (`/api/auth-config`), what's been said so far (`/api/history`), and here's a new message (`/api/chat`). With sign-in on, the page also loads Firebase's sign-in script from Google.
