# Privacy policy (template)

> A starting point for the privacy policy a social network asks for when you register an app for your own Postory
> server. Replace every `[…]`, delete what does not apply, and have it checked against the law that applies to you:
> this template is not legal advice. Publish it at a public address and give that address to each network.

**[Service name]** is a social media scheduling service run by **[your name or company]**, **[address]**
("we"). It runs Postory, open-source software, on our own server at **[FRONTEND_URL]**. This policy explains what
personal data the service handles and why. Last updated: **[date]**.

## Who may use it

[Only the members of our team / Our customers / Anyone who signs up at FRONTEND_URL.]

## What we collect

- **Your account:** email address, name, password (stored only as a hash), language and time zone.
- **Social accounts you connect:** the account's id, name, handle and picture, and the access tokens the network
  issues (stored encrypted). For each network only the permissions it asks for on its consent screen.
- **What you create:** posts, drafts, schedules, images, videos and other files you upload or generate, chats with
  the AI assistant, labels and settings.
- **Results of your posts:** the counts the networks report for posts you published through the service (views,
  likes, comments, followers), where the network provides them.
- **Your posts' history and the replies to them:** posts already on a connected account, and the replies and comments
  others left on them (their handle, name and text), so you can see and answer them.
- **Technical data:** server logs with IP addresses and times of requests, kept for [14] days for security. [Set Docker's log rotation, e.g. `max-size` and `max-file`, so this holds.]

We do not sell personal data and do not use it for advertising.

## Why we use it

To provide the service you asked for (performing our agreement with you): to sign you in, publish and schedule your
posts, show their results, and run the AI features you use. To keep it secure (our legitimate interest).

## Who else receives it

- **The social networks you connect** ([list them, e.g. X, Meta (Instagram, Facebook, Threads), TikTok, LinkedIn,
  Google (YouTube), Pinterest, Telegram]) receive the content you publish to them, under their own policies.
- **AI providers** we configured ([e.g. OpenRouter, Google]) receive the text and images you send to the AI
  features, to produce the answer. [If this server is linked to Postory Cloud: Postory Cloud receives the posts, media
  and AI requests it publishes or runs for us.]
- **Web search and media AI** we configured ([e.g. Exa, fal.ai]) receive the queries, links and media you send to
  those features.
- **Our hosting and storage providers:** [names], who store data on our behalf.
- **Email delivery:** [SMTP provider], for sign-in and notification emails.

## How long we keep it

As long as your account exists. When you delete a post, file or connected account it is deleted from the service;
when you delete your account, everything in it is deleted within [30] days, except what the law requires us to keep.
Backups keep deleted data until they are replaced, within [30] days.

## Your rights

You can see and correct your data and delete your account in the app's settings, or write to **[email]** for a
copy of your data or anything else. Where data
protection law applies to you (for example the GDPR), you may also object to or restrict processing and complain to
your data protection authority.

## Removing a connected network

Disconnect it in the app (Channels), or remove the app in that network's settings. When a network tells us you
removed the app or asked for deletion, we delete the tokens and data we hold for that account. Deletion requests from
Meta are handled at **[FRONTEND_URL]/api/meta/data-deletion**.

## Contact

**[email]**
