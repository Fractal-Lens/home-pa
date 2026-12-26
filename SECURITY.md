# Security

## Reporting a problem

Please report it privately, through GitHub: open the repo's **Security** tab and choose **Report a vulnerability**. Don't open a public issue, and don't post details anywhere else until a fix is out.

This is a personal project, so I can't promise a time. I aim to reply within a week.

## In scope

- **Privacy between members:** anything that lets one person read or change another person's chat or lists.
- **Sign-in:** anything that lets in someone who isn't on the allowed list.
- **The record:** anything that gets a change past the core's checks without being logged.
- **Forgetting:** text that `forget.py` says it erased but that is still in the live database.
- **Secrets:** anything that shows the OpenAI key, the session secret or someone's sign-in to a person or service that shouldn't have it.

## Out of scope

- Attacks that start with access to the server, its `.env` or its database. Whoever has those already controls the app, and [README.md](README.md) says so.
- A reply that's wrong or odd. The model can make mistakes. Report it if the reply gets past a check the code makes, such as a receipt for something that wasn't saved.
- Problems inside other services, such as OpenAI, Firebase, Google News and Open-Meteo.
- Hardening tips for the server in [LAUNCH_GUIDE.md](LAUNCH_GUIDE.md). They're welcome as ordinary issues.

## Supported versions

Only the latest release gets fixes.
