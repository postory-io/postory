# LinkedIn (personal profile)

1. Create an app at https://www.linkedin.com/developers/apps. LinkedIn asks for a Company Page to associate it with;
   any page you administer works.
2. On the **Products** tab add **Sign In with LinkedIn using OpenID Connect** and **Share on LinkedIn**. Both are
   granted at once, without review.
3. On the **Auth** tab add the redirect URL `<FRONTEND_URL>/accounts/linkedin/callback`, then copy the client id and
   secret into `.env`:

```
LINKEDIN_CLIENT_ID=
LINKEDIN_CLIENT_SECRET=
```

Optional: `LINKEDIN_REDIRECT_URI`.

Scopes: `openid profile email w_member_social`.

## What to know

- **Every 60 days a person reconnects.** LinkedIn gives these products no refresh token, so the access token ends
  after 60 days. Postory marks the channel as needing a reconnect and tells its owner; posts planned for it wait.
- Company Pages need LinkedIn's Community Management API, which LinkedIn grants only after its own review. Postory
  publishes to personal profiles.
