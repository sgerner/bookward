# Bookward

**Find your next book from lists you trust.** Bookward is a web app you run on your own computer. Give it a list of books you’ve read and a few ratings. It sorts new titles from your chosen sources, explains each pick, and keeps a shortlist for later.

[Install](#install-with-docker) · [Get your first picks](#your-first-picks) · [How it works](#how-it-works) · [Help](#help) · [All guides](docs/README.md)

<a href="docs/tour.md"><img src="docs/screenshots/discover.png" width="640" alt="Discover shows a featured book, why it matches, and options to shortlist, pass or snooze. Open the screenshot tour."></a>

[See the mobile view](docs/tour.md#mobile) · [Browse more screenshots](docs/tour.md)

## Install with Docker

You’ll need [Docker with Compose](https://docs.docker.com/compose/install/) running. The default setup works on a CPU. You can try the sample books without importing anything, paying for an AI service or connecting another app.

**1. Get Bookward.** [Download the ZIP](https://github.com/sgerner/bookward/archive/refs/heads/main.zip), extract it, and open a terminal in the folder containing `compose.yaml`.

<details>
<summary>Prefer Git? Clone the repository instead</summary>

```sh
git clone https://github.com/sgerner/bookward.git
cd bookward
```

</details>

**2. Set up the first run.** If you already have a `.env` file, skip to step 3. Otherwise, copy `.env.example` to `.env` with this command.

```sh
cp .env.example .env
```

Open `.env` in a text editor. After `ENGINE_SERVICE_SECRET=`, paste a random 64-character string of letters and numbers from a password manager. Save the file. Keep that value private. It lets the two parts of Bookward recognize each other.

**3. Start Bookward.** The first build downloads what it needs and can take a few minutes.

```sh
docker compose up --build -d --wait
```

**4. Open [Bookward on this computer](http://127.0.0.1:3000/login)** and create your account. The first person to sign up becomes the administrator. Keep the app local until you’ve done this. For access from another device, read the [hosting guide](docs/hosting.md).

## Your first picks

1. **Try Discover.** Open a sample book, read the match explanation and choose **Shortlist**. Open **Shortlist** to find it again.
2. **Add your ratings.** In **Settings → Library → Import a CSV file**, choose a reading export, then **Preview import**. Check the titles and ratings before confirming.
3. **Choose where to look.** In **Sources**, enable a list you like, disable **Bookward demo upcoming books** and refresh. Return to **Discover** when the new books finish scoring.

<details>
<summary>I don’t use a reading tracker</summary>

Choose **Download CSV template** in **Settings → Library**. Open it in a spreadsheet, enter titles and authors, and add ratings for a few books you loved and a few you didn’t. Save as CSV and preview the file before importing.

</details>

<details>
<summary>I already use Goodreads, StoryGraph or another tracker</summary>

Start with a full CSV or TSV export. Bookward recognizes several formats automatically. You can also use your own file with `Title` and `Author` columns. [See supported imports and troubleshooting](docs/troubleshooting.md#csv-tsv-or-goodreads-import-is-incomplete).

</details>

## How it works

Your **history** tells Bookward what you like. Your **sources** supply the choices. If you loved a mystery series but want a different writer, try **Discover → Author → New authors**. Bookward still uses your ratings for that series when it sorts the remaining books.

A higher score means a stronger match among the available titles. An 80 doesn’t mean an 80% chance you’ll enjoy the book. [Read how picks are ranked](docs/recommendations.md).

<details>
<summary>What leaves my computer?</summary>

The default ranker runs locally. Bookward contacts the feeds and book catalogs it uses to find titles, covers and descriptions. Those lookups can include book details. If you enable a remote AI provider, it also receives the inputs needed for that feature. [Review optional connections](docs/configuration.md).

</details>

## Help

<details>
<summary>The page won’t open, or I don’t see any books</summary>

Run `docker compose ps` in the Bookward folder. Both services should be healthy. Open the exact [local address](http://127.0.0.1:3000/login). If Discover is empty, clear filters and check your enabled sources. [Troubleshooting](docs/troubleshooting.md)

</details>

<details>
<summary>How do I stop, restart or update Bookward?</summary>

From the same folder, use `docker compose stop` to pause and `docker compose start` to resume. Keep your data and backup volumes. **Running `docker compose down -v` deletes both.** [Updates and backups](docs/hosting.md#updating-bookward)

</details>

[Develop locally](docs/development.md) · [Improve recommendations](docs/contributing-ranking.md) · [Report a bug](https://github.com/sgerner/bookward/issues) · [Report a security issue](SECURITY.md)
