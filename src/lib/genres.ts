// A genre filter value is either a raw subject or a curated "group:" genre.
// The engine owns the curated list (engine/afterword_engine/genres.py).
const GENRE_GROUP_PREFIX = "group:";

export function genreLabel(value: string): string {
  return value.startsWith(GENRE_GROUP_PREFIX)
    ? value.slice(GENRE_GROUP_PREFIX.length)
    : value;
}

/** Every filter value a book matches. */
export function bookGenreValues(book: {
  genres: readonly string[];
  genre_groups?: readonly string[];
}): string[] {
  return [...book.genres, ...(book.genre_groups ?? [])];
}
