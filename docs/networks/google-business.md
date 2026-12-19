# Google Business Profile (still being finished)

The code is in this repository but has not been proven on a live account yet. It posts updates, events and offers
(text up to 1,500 characters, one photo) to the business locations a person manages.

1. In https://console.cloud.google.com create a project (or reuse the one for [YouTube](youtube.md)) and request
   access to the **Business Profile APIs** with Google's application form. Until Google grants it, every call answers
   with a quota of 0.
2. Once granted, enable the **My Business Account Management API**, **My Business Business Information API** and
   **Google My Business API** (v4, local posts).
3. On the OAuth consent screen add the scope `https://www.googleapis.com/auth/business.manage`.
4. Create an OAuth client of type **Web application** with the redirect URI
   `<FRONTEND_URL>/accounts/google_business/callback`, and put it in `.env`:

```
GOOGLE_BUSINESS_CLIENT_ID=
GOOGLE_BUSINESS_CLIENT_SECRET=
```

Optional: `GOOGLE_BUSINESS_REDIRECT_URI`.

Google fetches each post's photo from this server's file store, so with the bundled store `FRONTEND_URL` must be a
public https address.

No video, archive or analytics: the Business Profile API offers none of them for local posts.
