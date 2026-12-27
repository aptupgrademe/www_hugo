# Blog imprint PGP key

The public key served at <https://www.apt-upgrade.me/publickey.asc> and listed
on the imprint page. Visitors use it to send Raphael encrypted email.

## Current key (rotated 2026-12-27)

| Field | Value |
|-------|-------|
| UID | Raphael Münch \<raphael@apt-upgrade.me\> |
| Type | ed25519 ([SC] primary) + cv25519 ([E] encryption subkey) |
| Key ID | `1A7AFD129252BC2F` |
| Fingerprint | `6296 71B1 624C 7EAE 2A9E 0909 1A7A FD12 9252 BC2F` |
| Created | 2026-12-27 |
| Expires | **2028-12-26** (both primary and subkey) |

Rotated because the previous key (`B487DFA14F1CB07E`, RSA 4096) carried the old
private Proton address in its UID. The blog's outward-facing address is now
`raphael@apt-upgrade.me`, so the UID had to change — a UID is part of the signed
key material and cannot be edited after the fact without re-signing.

Ed25519 instead of RSA 4096: the published key drops from 3163 to 664 bytes,
signatures are smaller and faster, and support is universal in anything released
in the last decade. Two years instead of five, because an expired key does less
damage than a forgotten one — renew with `gpg --quick-set-expire <fpr> 2y '*'`.

## Files in this directory

| File | Tracked in git? | Purpose |
|------|-----------------|---------|
| `publickey.asc` | **yes** | Public half. Safe to publish. The served copy lives in the content repo at `site/static/publickey.asc`; this one is the reference. |
| `privatekey.asc` | **no – gitignored** | Private half. **Never commit, never push anywhere.** |
| `revoke-1A7AFD129252BC2F.rev` | **no – gitignored** | Revocation certificate. Import and publish it if the key is ever lost or compromised. |

`.gitignore` blocks `privatekey.asc` and `*.rev`; `git check-ignore -v` confirms it.

## ⚠️ There is deliberately no off-repo backup

The private key exists **only** on hp3, in this directory and in `~/.gnupg`.
That is a conscious decision by the owner (2026-12-27), made with the trade-off
in view, not an oversight. The consequence, stated plainly so nobody has to
rediscover it:

**If hp3 is reinstalled — and a switch to Windows Server was under discussion on
2026-12-27 — the private key and the revocation certificate are gone.** A
gitignored file is not part of any repo backup; "it's in the repo" only means
"it sits in this directory on this machine". The key before last was lost in
exactly this way, and the key before *this* one would have been too: the backup
directory its README pointed to (`~/apt-upgrade-blog-pgp-backup-20260731/`) no
longer existed when this key was rotated.

So: before wiping hp3, copy `privatekey.asc` and `revoke-*.rev` somewhere else
first. Losing them is not fatal — a new key can always be generated and
published — but without the revocation certificate the old key stays valid
forever for everyone who already downloaded it.

## Set a passphrase

The key was generated **without a passphrase** so it is usable unattended. The
owner decided on 2026-12-27 to keep it that way for now; this section stays as
the instruction for when that changes. Add one before copying the key anywhere:

```bash
gpg --edit-key 1A7AFD129252BC2F     # then: passwd  ->  save
gpg --armor --export-secret-keys 1A7AFD129252BC2F > privatekey.asc
```

Re-export afterwards, otherwise this file still holds the unprotected key.

## Where the key is referenced

| Location | What to update on rotation |
|----------|---------------------------|
| `www_hugo_content/site/static/publickey.asc` | the served file (Hugo copies `static/` into `public/`) |
| `www_hugo_content/tools/src/publickey.asc` | reference copy used by the tooling |
| `site/content/de/impressum-de.md` | Key ID + fingerprint |
| `site/content/en/impressum.md` | Key ID + fingerprint |
| `site/content/es/aviso-legal.md` | Key ID + fingerprint |
| `site/content/fr/mentions-legales.md` | Key ID + fingerprint |
| `www_hugo_content/tools/src/export.json` | Key ID + fingerprint (legacy export) |

## Rotating again

1. `gpg --batch --passphrase '' --quick-generate-key "Raphael Münch <raphael@apt-upgrade.me>" default default 2y`
2. `gpg --quick-set-expire <fpr> 2y '*'` so the subkey expires with the primary.
3. Export: `--armor --export` to `publickey.asc`, `--armor --export-secret-keys`
   to `privatekey.asc`, and copy the `.rev` out of `~/.gnupg/openpgp-revocs.d/`.
4. Replace the two copies in the content repo, update the four imprint pages and
   `export.json`, rebuild, deploy.
5. Publish the **old** key's revocation certificate, otherwise old copies stay
   trusted. Commit only `publickey.asc` and this README.

## The previous key is revoked (2026-12-27)

`B487DFA14F1CB07E` (RSA 4096, UID `raphael.muench@proton.me`) was revoked by
importing the revocation certificate that was generated with it in July. The
revoked public key is served at
`https://www.apt-upgrade.me/publickey-B487DFA14F1CB07E-revoked.asc` and the four
imprint pages (de, en, es, fr) link to it, so anyone who still holds the old key
can import the revocation.

Two notes for next time:

- A revocation certificate written by `gpg --generate-revocation` has a colon in
  front of the five dashes, on purpose, so it cannot be imported by accident.
  Strip it (`sed 's/^:-----/-----/'`) before importing.
- The revocation date shown afterwards is the date the **certificate** was
  created, not the day it was applied: here `[revoked: 2026-07-31]`. That is
  normal for a pre-generated certificate and not an error.
- The key was never uploaded to a keyserver; the blog was its only distribution
  channel, so publishing the revoked key there is the whole of the revocation.
