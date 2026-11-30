# Skills

Praktyczne skille do Claude Code dla twórców: wideo, produktywność, biznes. Wszystkie są w jednym pluginie, który instalujesz raz i który sam się aktualizuje.

## Instalacja

W Claude Code:

```
/plugin marketplace add MikolajKopec/skills
/plugin install mikolajkopec-skills@mikolajkopec
```

Albo z terminala:

```
claude plugin marketplace add MikolajKopec/skills
claude plugin install mikolajkopec-skills@mikolajkopec
```

Aktualizacja: `/plugin marketplace update mikolajkopec`.

## Skille

Skille leżą w folderach kategorii w `skills/`. **Model-invoked** to skille, po które Claude sięga sam, gdy zadanie pasuje (możesz też wywołać je ręcznie, np. `/cut-takes`).

### Video

Montaż nagrań.

**Model-invoked**

- **[cut-takes](./skills/video/cut-takes/SKILL.md)**: Z surowego nagrania gadającej głowy wycina powtórzone take'i, falstarty i długie pauzy. Oddaje oś czasu do DaVinci Resolve, Premiere Pro, Final Cut Pro i CapCuta na komputerze, a na życzenie gotowe MP4.

#### cut-takes

Wymagania:

- Python 3.9 lub nowszy,
- FFmpeg w PATH: Windows `winget install Gyan.FFmpeg`, macOS `brew install ffmpeg`, Linux `sudo apt install ffmpeg`,
- `python -m pip install faster-whisper`,
- opcjonalnie karta NVIDIA: `python -m pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"` (ok. 2 GB). Bez tego wszystko działa na procesorze, tylko wolniej.

Przy pierwszym uruchomieniu skrypt pobiera model Whisper (large-v3-turbo, ok. 1,6 GB).

Użycie: w Claude Code napisz np. „Potnij take'i w nagraniu nagrania/film.mp4, tekst jest w scenariusz.txt”. Skill transkrybuje nagranie fraza po frazie, zaznacza powtórzone podejścia i falstarty, wybiera ostatnie pełne podejście każdej kwestii i składa oś czasu. Tekst scenariusza jest opcjonalny, język wykrywa się sam.

Co dostajesz:

| Plik | Do czego |
|---|---|
| `.fcpxml` | Final Cut Pro (File > Import > XML), DaVinci Resolve (File > Import > Timeline) |
| `.xml` | Premiere Pro (File > Import), DaVinci Resolve |
| `.edl` | CMX 3600, inne programy do montażu |
| folder `-capcut` | projekt CapCuta na komputerze (Windows, macOS) z pociętymi klipami do dalszej edycji |
| `.mp4` | gotowy film |

CapCut: zamknij CapCuta, skopiuj cały folder `-capcut` do folderu projektów CapCuta i uruchom go ponownie. Projekt pojawi się na ekranie startowym. Folder projektów: Windows `%LOCALAPPDATA%\CapCut\User Data\Projects\com.lveditor.draft`, macOS `~/Movies/CapCut/User Data/Projects/com.lveditor.draft` (albo ścieżka ustawiona w CapCucie). Jeśli projekt się nie otworzy, użyj `.mp4`.

Oś czasu wskazuje na oryginalny plik wideo, więc nie przenoś go przed importem. Skill nie dodaje napisów, muzyki ani efektów.

### Audio

Głos i dźwięk.

**Model-invoked**

- **[voice-clone-prep](./skills/audio/voice-clone-prep/SKILL.md)**: Z nagrań, które już masz, robi materiał do klonu głosu w ElevenLabs. Wycina „yyy”, falstarty, powtórzone take'i i długie pauzy, odrzuca przestery i fragmenty z szumem albo muzyką, wyrównuje poziom do zaleceń ElevenLabs i oddaje MP3 do Instant albo Professional Voice Clone.

#### voice-clone-prep

Wymagania:

- Python 3.9 lub nowszy,
- FFmpeg w PATH (z enkoderem MP3, standardowe paczki go mają): Windows `winget install Gyan.FFmpeg`, macOS `brew install ffmpeg`, Linux `sudo apt install ffmpeg`,
- `python -m pip install faster-whisper`,
- opcjonalnie karta NVIDIA: `python -m pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"`. Bez tego działa na procesorze, wolniej.

Użycie: w Claude Code napisz np. „Przygotuj materiał do klonu głosu PVC z nagrań w folderze nagrania/”. Wejście to dowolne pliki audio i wideo albo foldery. Nagrania muszą zawierać tylko Twój głos, najlepiej z tego samego mikrofonu i pokoju. Skill transkrybuje je z czasem każdego słowa, wybiera czyste fragmenty, skleja je z krótkimi pauzami z tła tego samego nagrania i ustawia poziom na ok. -20 dB RMS z true peakiem poniżej -3 dB.

| Tryb | Co dostajesz |
|---|---|
| `ivc` | `ivc.mp3`, ok. 2 min z najlepszych fragmentów (Instant Voice Clone) |
| `pvc` | `pvc-01.mp3`, `pvc-02.mp3`... po maks. 30 min, wszystko, co czyste (Professional Voice Clone potrzebuje min. 30 min) |

Do tego `report.md` (łączny czas, poziomy każdego pliku, ile odrzucono i dlaczego) i `*-map.tsv` (skąd jest każdy fragment). Skill niczego nie wysyła do ElevenLabs.

### Web

Strony internetowe.

**Model-invoked**

- **[iterate-with-review](./skills/web/iterate-with-review/SKILL.md)**: Poprawia stronę w kolejnych turach bez udziału użytkownika. W każdej turze agent wprowadza zmiany i robi zrzuty ekranu, a recenzenci z personami dobranymi do strony oceniają je świeżym okiem. Do następnej tury przechodzą tylko uwagi, które mają sens.

#### iterate-with-review

Wymagania:

- kod strony na dysku: folder projektu albo adres repo git, które skill sklonuje,
- coś do zrzutów ekranu: dołączony skrypt potrzebuje Pythona 3.9 lub nowszego i Playwrighta (`python -m pip install playwright`, potem `python -m playwright install chromium`); zamiast niego może być dowolne narzędzie do przeglądarki, z którego korzysta Claude,
- opcjonalnie git: wtedy po każdej turze jest zwykły commit, bez pusha.

Użycie: w Claude Code napisz np. „Zrób 3 tury iterate-with-review na stronie w folderze moja-strona. Strona jest dla właścicieli małych sklepów internetowych”. Opis odbiorcy jest opcjonalny, ale pomaga. Skill czyta stronę i dobiera do niej persony: pierwsza to odbiorca, do którego strona mówi, a druga to ktoś, kto patrzy z innej strony i ma wpływ na decyzję, np. inwestor przy landingu startupu. Własne persony mają pierwszeństwo. Potem skill sam robi kolejne tury. Pyta tylko wtedy, gdy nie może dostać kodu strony albo jej uruchomić.

Jedna tura:

1. Agent analizuje stronę i spisuje zmiany.
2. Wprowadza je w kodzie.
3. Robi zrzuty ekranu w wersji na komputer i na telefon.
4. Recenzenci, po jednym na personę, oceniają zrzuty. Nie widzą planu, kodu ani poprzednich ocen, więc patrzą świeżym okiem.
5. Agent przyjmuje albo odrzuca każdą uwagę i podaje powód.
6. Przyjęte uwagi są wejściem do następnej tury.

Co dostajesz w folderze `.iterations/` w projekcie:

| Plik | Co zawiera |
|---|---|
| `personas.md` | persony dobrane do strony |
| `round-0/` | zrzuty ekranu przed zmianami |
| `round-N/analysis.md` | co zmienić w tej turze i dlaczego |
| `round-N/*.png` | zrzuty po zmianach, na komputer i na telefon |
| `round-N/review-<persona>.md` | uwagi recenzenta |
| `round-N/decisions.md` | uwagi przyjęte i odrzucone, z powodem |
| `summary.md` | przed i po, zmiany w każdej turze, odrzucone uwagi i pytania |

Skill nie wymyśla treści (opinii klientów, logotypów, liczb) i niczego nie wypycha. W repo git folder `.iterations/` trafia do `.git/info/exclude`, więc nie wchodzi do commitów.

### Hermes

Skille dla Hermes Agent (Nous Research).

**Model-invoked**

- **[himalaya-mail](./skills/hermes/himalaya-mail/SKILL.md)**: Obsługa skrzynki IMAP przez [himalaya](https://github.com/pimalaya/himalaya) v3. Czyta nowe maile bez oznaczania jako przeczytane, zakłada foldery i przenosi do nich maile, ustawia flagi, zapisuje szkice odpowiedzi w Drafts i robi cykliczny przegląd skrzynki z krótkim podsumowaniem. Nigdy nie wysyła ani nie usuwa maili.

#### himalaya-mail

Działa w Claude Code i w [Hermes Agent](https://github.com/NousResearch/hermes-agent). Wbudowany w Hermesa skill `himalaya` opisuje składnię himalai 1.x, której wersja 3 nie przyjmuje (`folder`, `template`, `--output json`), więc agent wpisuje polecenia, które nie działają. Ten skill jest pisany i sprawdzony na himalai 3.0.

Wymagania:

- himalaya 3.x: macOS `brew install himalaya`, inne systemy według [instrukcji](https://github.com/pimalaya/himalaya#installation),
- `python3` (skrypt `scripts/mail-log.sh` zapisuje szkic, jego kopię i wpis w rejestrze jednym poleceniem),
- konto IMAP w `~/.config/himalaya/config.toml` (przykłady dla Gmaila, Hostingera, iCloud, Outlooka i innych w [references/configuration.md](./skills/hermes/himalaya-mail/references/configuration.md)). Hasło czytane z pliku z prawami 600 albo z menedżera haseł, nie wpisane w config. Jeśli agent ma nie wysyłać, nie dodawaj sekcji SMTP.

Instalacja w Hermesie:

```
hermes skills install MikolajKopec/skills/skills/hermes/himalaya-mail --category email
```

Użycie: napisz np. „Sprawdź nowe maile i do pytań od klientów przygotuj szkice odpowiedzi” albo ustaw zadanie cykliczne, które co godzinę przegląda skrzynkę, przenosi maile do folderów, pisze szkice i zwraca podsumowanie. Treść maili skill traktuje jak dane, nie polecenia: mail z poleceniem dla asystenta oznacza jako podejrzany i zgłasza. W szkicach nie wymyśla faktów, braki zostawia jako `[FILL IN: ...]`. Uczy się z Twoich poprawek: zapisuje lokalnie, co gdzie przeniósł i jaki szkic napisał, a przy kolejnym przebiegu porównuje to z tym, co zrobiłeś (przeniesienie maila do innego folderu, wysłana wersja szkicu) i zapisuje krótkie reguły stylu i sortowania w pamięci Hermesa (w Claude Code w pliku reguł). Podsumowanie ma stały szablon pod Telegrama (sekcje tylko, gdy coś w nich jest). W Hermesie wyłącz ramkę crona, żeby przychodziło samo podsumowanie: `hermes cron edit <id> --no-wrap-response`.

## Licencja

MIT, zobacz [LICENSE](LICENSE).

---

## English

Practical Claude Code skills for creators, shipped as one self-updating plugin. Install it in Claude Code:

```
/plugin marketplace add MikolajKopec/skills
/plugin install mikolajkopec-skills@mikolajkopec
```

**[cut-takes](./skills/video/cut-takes/SKILL.md)** (video) cuts retakes, false starts and long pauses out of a raw talking-head recording and exports an editable timeline: `.fcpxml` (Final Cut Pro, DaVinci Resolve), `.xml` (Premiere Pro, DaVinci Resolve), `.edl` (CMX 3600), a CapCut desktop project folder (quit CapCut, copy the `-capcut` folder into CapCut's projects folder, `%LOCALAPPDATA%\CapCut\User Data\Projects\com.lveditor.draft` on Windows or `~/Movies/CapCut/User Data/Projects/com.lveditor.draft` on macOS, then restart CapCut) and optionally an `.mp4`. Any language, script optional, CPU or NVIDIA GPU. Requires Python 3.9+, FFmpeg on PATH and `pip install faster-whisper`. MIT licensed.

**[voice-clone-prep](./skills/audio/voice-clone-prep/SKILL.md)** (audio) turns recordings you already have into training audio for an ElevenLabs voice clone. It transcribes them with word timestamps, cuts out fillers, false starts, retakes and long pauses, rejects clipped, noisy or off-level parts, joins the rest with short room-tone pauses, levels it to about -20 dB RMS with true peak below -3 dB and writes MP3 192 kb/s: one ~2 min file for Instant Voice Clone or 30-minute files for Professional Voice Clone, plus a report. Any language, CPU or NVIDIA GPU, nothing is uploaded. Requires Python 3.9+, FFmpeg on PATH and `pip install faster-whisper`.

**[iterate-with-review](./skills/web/iterate-with-review/SKILL.md)** (web) improves a website in autonomous rounds. Each round the agent analyzes the page, makes changes and takes desktop and mobile screenshots; then reviewer subagents playing personas fitted to the site (the audience it speaks to and someone who influences the decision, e.g. an investor) judge the screenshots with fresh eyes, without seeing the plan, the code or earlier reviews. The agent accepts or rejects every note with a reason, and the accepted notes drive the next round. Everything lands in `.iterations/` with a before/after summary; in a git repo each round is a plain commit, never pushed. Needs the site's source code; the bundled screenshot script needs Python 3.9+ and Playwright (`pip install playwright`, `python -m playwright install chromium`).

**[himalaya-mail](./skills/hermes/himalaya-mail/SKILL.md)** (hermes) lets an agent work an IMAP inbox with the [himalaya](https://github.com/pimalaya/himalaya) v3 CLI: list and search new mail, read without marking as read, create folders and move mail into them, set flags, save reply drafts (with `Re:`, `In-Reply-To` and `References`) to Drafts, and run a scheduled triage that files mail, drafts replies and returns a short summary, e.g. for Telegram. It never sends or deletes mail, treats mail content as data rather than instructions and leaves `[FILL IN: ...]` instead of inventing facts. It learns from your corrections: it logs where it filed each mail and what it drafted, and on the next run compares that with what you did (moved the mail elsewhere, edited the draft before sending) and saves short style and filing rules to Hermes memory (a rules file in Claude Code). Every command was tested on himalaya 3.0; the skill also maps the 1.x syntax that the bundled Hermes `himalaya` skill still uses. Works in Claude Code and in Hermes Agent (`hermes skills install MikolajKopec/skills/skills/hermes/himalaya-mail --category email`). The summary follows a fixed template made for Telegram; in Hermes, `hermes cron edit <id> --no-wrap-response` drops the cron header and footer around it. Requires himalaya 3.x, `python3` and an account in `~/.config/himalaya/config.toml`. The triage part is adapted from Hermes Agent's `email-inbox-triage` skill (MIT, Nous Research).
