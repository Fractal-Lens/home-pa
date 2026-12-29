# Plugs to the outside

The harness in [`skein/`](../skein/) doesn't know which model it's talking to, or how people sign in. These files connect it to OpenAI and to Google sign-in.

| File | What it does |
| --- | --- |
| [`openai_seat.py`](openai_seat.py) | **The model.** Sends the finished prompt to OpenAI, passes on the tools the model asks for, and hands back the reply. Every call has a length limit and a time limit, and one turn gets at most four rounds of tools. Each turn uses its own copy, so two people's turns can run side by side. |
| [`firebase_auth.py`](firebase_auth.py) | **Google sign-in,** through Firebase, and the list of who's allowed in. |
| [`auth_base.py`](auth_base.py) | **What any sign-in service must provide,** and how a person's private session ID is made. It's made from their account ID and a secret only the server holds, so it gives away no name and no email address. |
| [`env.py`](env.py) | **The settings.** Reads the `.env` file. |

**Want another model, or another place to store the record?** Each one is a file of its own, called a connector. [CONTRIBUTING.md](../CONTRIBUTING.md) says how, and [`tests/contracts/`](../tests/contracts/) has a small example of each and the tests it has to pass.
