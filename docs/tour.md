# A tour of Bookward

[Bookward](../README.md) · [All guides](README.md)

These screenshots use Bookward's bundled, sanitized demo catalog and default connection settings. A fresh install includes a small sample so you can explore before connecting your own library. The captures use dark mode with the default Cerberus theme. Desktop images are 1600 × 1000; mobile images use a 390 × 844 CSS pixel viewport and are saved at 2× resolution.

## Desktop

![Bookward's Discover screen in dark Cerberus mode, featuring the top pick, ranked book cards with covers and metadata, a Search and filters control, and one-row shortlist, pass, and one-click snooze actions.](screenshots/discover.png)

![Bookward's Sources screen in dark Cerberus mode, showing the bundled demo list, public feeds, refresh cadence, source controls, and add-source form.](screenshots/sources.png)

![Bookward's tabbed Settings screen in dark Cerberus mode, showing the section tabs and the Library tab's export options.](screenshots/settings.png)

## Mobile

<table>
  <thead>
    <tr><th scope="col">Discover</th><th scope="col">Sources</th><th scope="col">Settings</th></tr>
  </thead>
  <tbody>
    <tr>
      <td><a href="screenshots/discover-mobile.png"><img src="screenshots/discover-mobile.png" alt="Bookward's Discover page on a mobile viewport, showing the featured top pick, ranked book cards, and bottom navigation." width="220"></a></td>
      <td><a href="screenshots/sources-mobile.png"><img src="screenshots/sources-mobile.png" alt="Bookward's Sources page on a mobile viewport, showing the source list and filters." width="220"></a></td>
      <td><a href="screenshots/settings-mobile.png"><img src="screenshots/settings-mobile.png" alt="Bookward's Settings page on a mobile viewport, showing the section tabs and library export options." width="220"></a></td>
    </tr>
  </tbody>
</table>

Choose the feeds that shape your recommendations. A permanent source can refresh on a schedule; a one-time import stays in your discovery pool without being polled again. Settings is where you import reading history, choose an embedding provider, connect Librarr, and optionally configure a weekly digest.

## Features

### For readers

- Import a complete CSV or TSV export (up to 10 MB or 20,000 books) from Goodreads, The StoryGraph, BookWyrm, Calibre, Open Library, OpenReads, LibraryThing, Hardcover, or Fable — including fractional ratings, read dates, and unread shelves — or extract metadata locally in your browser from EPUB/OPF files and Calibre `metadata.db` libraries.
- Refresh your 100 most recent Goodreads reads from a public read shelf. Goodreads retired its RSS feeds in October 2026, so Bookward uses the public shelf widget, which has ratings but no read dates; import a CSV export to add dates.
- Scan physical book ISBN barcodes directly with your device camera in **Check a book** to look up a title against your library and taste profile.
- Combine reading history with author, subject, text-similarity, and soft-ranked **Mood & Pace** filters (persisted in Discover and Shortlist URLs).
- Review recommendations in Discover's refreshed layout to shortlist, pass, or **one-click Snooze** for a configurable duration (with expiring deferral dates, shortlist snooze, and started-series holds). Undo a recent choice, or revisit passed and deferred books from Past decisions.
- Search Librarr directly from a recommendation as the lead Discover action, add a matching ebook or audiobook, auto-shortlist added titles, and automatically resurface Librarr downloads that fail or never arrive.
- Explore your **Reading History** rebuilt around your books: save favorite **quotes** with spaced-repetition review and mastery controls, track copy-level call numbers, disposition, replacement values, and annual book spending, and view your reading year wrap-up.
- Choose from 24 WCAG-calibrated visual themes and light, dark, or system appearance modes, organized in a clean tabbed Settings view.

### For curious tinkerers

- Start with a zero-download local hashing embedder that works on CPU-only machines.
- Switch to FastEmbed, Ollama, or an OpenAI-compatible remote embedding endpoint when you want to experiment.
- Add permanent feeds or one-time imports from public, HTTPS-accessible pages, or batch-import and export custom feed subscriptions as OPML.
- Set source refresh cadence to manual-only, every 6 hours, daily, or weekly.
- Send weekly digests to Discord, SMTP email, or both, with minimum-score and “only new books” controls. Emails include an HTML version with covers and synopses (covers load from their original image hosts) and a plain-text version.
- Automatic retries keep the original order and skip books that are now read, muted, or otherwise ineligible. They leave gaps unfilled. A manual retry sends the stored message only if all its picks are still eligible. When delivery completes, “only new books” remembers picks from every successful channel.
- Digests can also list loans, hold pickups, and snoozed books due soon (14 days by default, plus anything overdue), and are then sent for those deadlines even with no new books. This is off by default: turning on “Include upcoming deadlines” in Settings sends the names of people and libraries books are loaned to or from to every enabled channel. The same dates download from Settings as a reading calendar (`.ics`).

### For self-hosters

- SvelteKit frontend and FastAPI engine run independently, with no external scheduler required.
- SQLite stores a separate catalog, reading history, shortlist, settings, and jobs for each account in one persistent volume.
- Scheduled, WAL-safe database snapshots, manual backups, and an in-app restore flow help recover a self-hosted installation.
- Integration keys are encrypted in the engine database and are never returned to the browser.
- Public source fetching rejects private, loopback, link-local, and metadata addresses.
- Docker images are built in CI and published to GitHub Container Registry from version tags.
