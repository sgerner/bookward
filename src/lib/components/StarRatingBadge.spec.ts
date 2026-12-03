import { describe, expect, it } from "vitest";
import { render } from "svelte/server";
import StarRatingBadge from "./StarRatingBadge.svelte";

describe("StarRatingBadge", () => {
  it("renders plural screen-reader rating text and hides star glyph without aria-label", () => {
    const { body } = render(StarRatingBadge, {
      props: { rating: 4 },
    });

    expect(body).toContain('class="badge preset-tonal-secondary"');
    expect(body).toContain('<span aria-hidden="true">4 ★</span>');
    expect(body).toContain('<span class="sr-only">Your rating: 4 stars</span>');
    expect(body).not.toContain("aria-label");
  });

  it("renders singular screen-reader text for a 1-star rating and supports custom classes", () => {
    const { body } = render(StarRatingBadge, {
      props: {
        rating: 1,
        class: "shrink-0 text-xs font-semibold text-primary-600-400",
      },
    });

    expect(body).toContain('class="shrink-0 text-xs font-semibold text-primary-600-400"');
    expect(body).toContain('<span aria-hidden="true">1 ★</span>');
    expect(body).toContain('<span class="sr-only">Your rating: 1 star</span>');
    expect(body).not.toContain("aria-label");
  });

  it("renders quarter-star and arbitrary imported fractional ratings losslessly and omits markup when null or zero", () => {
    const quarter = render(StarRatingBadge, { props: { rating: 0.25 } }).body;
    expect(quarter).toContain('<span aria-hidden="true">0.25 ★</span>');
    expect(quarter).toContain('<span class="sr-only">Your rating: 0.25 stars</span>');

    const imported = render(StarRatingBadge, { props: { rating: 3.33 } }).body;
    expect(imported).toContain('<span aria-hidden="true">3.33 ★</span>');
    expect(imported).toContain('<span class="sr-only">Your rating: 3.33 stars</span>');

    expect(render(StarRatingBadge, { props: { rating: null } }).body).not.toContain("★");
    expect(render(StarRatingBadge, { props: { rating: 0 } }).body).not.toContain("★");
  });
});
