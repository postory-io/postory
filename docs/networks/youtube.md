# YouTube

1. In https://console.cloud.google.com create a project and enable the **YouTube Data API v3**.
2. Set up the **OAuth consent screen** (Google Auth Platform → Branding): app name, support email, your privacy
   policy and terms URLs, and the authorized domain of `FRONTEND_URL`. Under **Data access** add the scopes
   `https://www.googleapis.com/auth/youtube.upload` and `https://www.googleapis.com/auth/youtube.readonly`.
3. Under **Clients** create an OAuth client of type **Web application** with the authorized redirect URI
   `<FRONTEND_URL>/accounts/youtube/callback`, and copy its id and secret into `.env`:

```
YOUTUBE_CLIENT_ID=
YOUTUBE_CLIENT_SECRET=
```

Optional: `YOUTUBE_REDIRECT_URI`.

## What to know

- **Publish the consent screen ("In production").** While it is in **Testing**, only the test users you list can
  connect and Google ends their access after 7 days, so a channel stops publishing every week. In production without
  Google's verification, people see an "unverified app" warning they can click through, and Google caps the number of
  users; verification of these sensitive scopes lifts both.
- **Quota.** A new project gets 10,000 units a day and an upload costs far more than a read: a few uploads a day fit.
  Ask Google for more under the API's Quotas page if you need it.
- One connection is one channel. A person with several channels (brand accounts) connects each one.
