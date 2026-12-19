# Security

## Reporting a vulnerability

Please do not open a public issue, discussion or pull request for a security problem.

Report it privately:

- **Preferred:** GitHub's private vulnerability reporting: the **Security** tab of this repository → **Report a
  vulnerability**.
- **Or by email:** support@postory.io

Tell us what is affected, how to reproduce it, and what an attacker could do with it. We answer within 3 working days,
keep you informed while we fix it, and credit you in the advisory unless you would rather not be named.

Please give us a reasonable time to fix it before you disclose it. Test only on a server you run yourself: never
against postory.io or anyone else's server, and never by reading data that is not yours or disrupting a service.

## Supported versions

Fixes go into the latest release. Keep your server on it ([docs/updating.md](docs/updating.md)).

## Running it safely

- Keep `.env` private and backed up; it holds the keys that encrypt connected accounts' tokens.
- Leave `REGISTRATION_ENABLED=false` unless you want strangers to sign up.
- Serve it over https (`./setup.sh https://…` makes the certificate) and keep Docker and the host updated.
