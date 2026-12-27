# Security

## Reporting a problem

Please don't open a public issue. Use **Security > Report a vulnerability** on the repository's GitHub page. Never include your cookies, request headers, tokens or `.login` files in a report or an issue.

## How logins are handled

| | |
|---|---|
| YouTube Music | Session cookies, limited to the ones that make up a login |
| Spotify | Access and refresh tokens with read-only permissions, and your Client ID. No client secret is used |
| Windows | Encrypted with DPAPI for the current user, in `youtube.login` and `spotify.login` |
| macOS, Linux | Stored in the system keychain through `keyring`. Without one, kept in memory only |

- Cookies are sent only over HTTPS to `youtube.com` and its subdomains. Redirects elsewhere are not followed.
- The Spotify login uses PKCE and a random `state`, so an answer to someone else's request, or an error sent by another website, is ignored.
- Firefox locks its cookie file, so the app reads a temporary copy, takes the YouTube cookies and deletes the copy right away. The login window's temporary profile is deleted when it closes, also when you close the app first. Anything a crash leaves behind is deleted at a later start, once it is over an hour old.

## The window

The window is a web page served by the app on `127.0.0.1`, on a random port.

- Every request needs a random key. The page gets it by handing in a ticket that works once, because other programs can see the address a browser was started with.
- Requests with another `Host` are refused, which stops websites that point their own name at your computer.
- A strict Content Security Policy allows only the page's own script and font, and images from Spotify.
- The page never receives cookies or tokens.

## What is out of scope

- Programs running under your own user account. They can decrypt the logins the same way the app does.
- While the login window is open, its debugging port is reachable by programs on your computer, though not by websites or the network.
