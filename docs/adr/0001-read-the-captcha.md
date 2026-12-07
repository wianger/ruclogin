# Sign in automatically, captcha included, with a small submission budget

`ruclogin` reads the sign-on captcha with `ddddocr` and submits the form
itself, falling back to the browser when it cannot. This restores something the
rewrite had deliberately dropped: the original `panjd123/ruclogin`, which this
package replaces, has always done it.

## Why it came back

Without it, a run is bounded by the life of a session — measured at well under
two hours — because the single sign-on wants a person and nobody is awake at
three in the morning to be one. Everything else in this tool is built for a
night left alone, and #6 quantified what that limit costs: with the session
dead halfway through a two-hour night, eighteen of the eighteen remaining
rounds sent nothing.

The judgement is the user's to make and they have made it, in writing, twice:
the warning that students have been penalised for automated course selection is
text they maintain in their own README. This is their account, their
credentials and their institution.

## The budget, which is the whole design

Two costs, and they are nothing alike:

- **Reading an image, and asking for a fresh one, are free.** The captcha
  arrives as a `data:` URI already in the page, so reading it is not a request;
  refreshing it is a client-side click. Nothing is spent and nothing is
  counted.
- **Submitting a guess is the only thing that is ever counted against an
  account.**

So a misread is never submitted — the image is refreshed and read again, up to
twenty times — and only a well-shaped result, four ASCII alphanumerics, is
worth spending a submission on. Submissions are capped at **three**.

The original allows twenty, and retries them blind. That is the part not
copied. A refusal is retried only when the page's own alert positively
identifies the captcha as the problem; a wrong password is never submitted
twice, and — deliberately — neither is a complaint we do not recognise.
Guessing "probably the captcha" when the page said something else is precisely
how an account ends up locked, so unknown means stop.

## What it costs

`ddddocr` pulls in `onnxruntime`: a machine-learning runtime, in a tool that
replays an HTTP request. It is a required dependency because automatic sign-in
is wanted everywhere rather than as an extra, so every install now pays for it.
The import is deferred to first use, so commands that only read a saved session
do not start it up.

The recogniser is also the most fragile thing here. It will be wrong sometimes,
and a change to the captcha breaks it silently — which is survivable only
because the fallback is the browser that used to be the only path, and because
a failure during a run is now said aloud rather than passing in silence (#6):
rucourse logs it, emails once, and tries again at the next Interlude. It stops
only when no sign-in can succeed without a person: no saved password, a wrong
one, or a locked account.
