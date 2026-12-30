# What phone pairing protects, and what it does not

The TV serves one page over plain HTTP on the local network while the setup screen is open. A TV has no name that a public
certificate authority would certify, and a self-signed certificate would only teach people to click through a warning.

## How it works

* The QR code holds the address and a random 128-bit secret after the `#`. Browsers never send that part. Without a camera, the
  person types a 6-character code from a 31-letter alphabet.
* The page and the TV each make a fresh X25519 key pair. The message keys come from the shared result and the secret or code, using
  HMAC-SHA256. Messages are encrypted with HMAC-SHA256 in counter mode and then authenticated.
* The code itself is never sent. A wrong code makes authentication fail, which counts as an attempt. The fifth failure closes the
  server, and the TV has to be asked for a new code.
* Browsers switch off WebCrypto on plain HTTP pages, so the page carries its own implementation. Tests check it against the Python
  side, the RFC 7748 vectors and `hashlib`. A browser without `BigInt` is told to stop; there is no unencrypted fallback.

## Protected

* Someone who only listens on the network (open Wi-Fi, a mirrored port) sees neither the login, the folder list nor the Live TV
  playlist address the phone sends.
  They cannot test guesses of the code against a recording, because the X25519 result is unknown to them.
* Someone on the network without the code cannot add sources, read what was found, or make the TV connect anywhere.
* Web pages open on the phone or a computer cannot use the server: the `Host` header must be the exact address (DNS rebinding), the
  `Origin` header must match (CSRF), and only JSON is accepted. Replayed messages have no effect.
* Requests are limited in size (32 KB), time (15 s) and number (12 at once). The server ends after 15 minutes without
  success (a new code appears) or when the screen closes. After a success it refuses every other request and only repeats the
  result of that one job, until the phone confirms it or for 60 seconds, so a phone on a slow link is not told that it failed.
  The same encrypted message sent again gets the number of the job it started, and is not run twice. It does not start on a public IP address.

## The Live TV playlist address

An address from a TV provider usually holds the customer's login, so it is treated like a password.

* The phone sends it inside the same encrypted message as the folders, as `live_tv`. Only `http` and `https` addresses without a user name
  before the server name are accepted. Error messages never repeat it.
* The TV asks for the first 4 KB of it once, to tell the phone whether a channel list is there. Nothing is saved if not.
* It is stored in `addon_data/plugin.video.lantern.tv/playlist.json` with mode 600, and the channels next to it in `channels.db`, also 600.
  Neither is encrypted. The TV never shows the address again, and `plugin://` addresses hold only ids.
* Our add-ons never log the address or a stream address. Kodi itself does not either at its normal log level, as far as the
  tests in `tests/integration/test_live_tv.py` go: playing HLS and MPEG-TS, a dead channel, a stream that ends.
  **With debug logging switched on, Kodi and ffmpeg write stream addresses to the log**, and these often hold the same login.
* A profile file from another app can carry one too. The question on the TV then names the server and says that there is a playlist.

## Not protected

* **Someone who can change traffic** (ARP spoofing, a hostile router) can replace the page itself and read whatever is typed. No
  cryptography delivered by that page can prevent this. On a network you do not trust, type the login with the TV remote.
* The answers from the TV (names of shares and folders, success or failure) are not encrypted.
* Someone on the network can deliberately use up the five attempts and so interrupt a pairing.
* Kodi stores logins unencrypted in `passwords.xml` in its private data folder. The add-on writes them there because Kodi reads
  nothing else.
* `http://` and `dav://` servers receive the login readable on every request. The page says so. SMB, `https://` and `davs://` do not.
* An `http://` playlist address, and most streams, travel readable over the internet. The page says so for the playlist.
* The X25519 code in Python is not constant time. Keys live for one pairing, so timing them is not a practical attack here.

The construction uses standard parts in a standard order, but nobody outside this project has reviewed it.
