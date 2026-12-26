import credits from "./dishes/credits.json";

/** The photos are free to use as long as we say whose they are. */
export function Credits() {
  return (
    <details className="credits">
      <summary>About the photos</summary>
      <p>They show what a dish of that name can look like, not the plate you will get. All are cropped, and those on the first page are cut out and taken to pieces, with the parts of each vessel that the food hid drawn in. The page's look follows Seoul, a free design by MotionSites.ai.</p>
      <ul>
        {credits.map((c) => (
          <li key={c.dish}>{c.dish}: <a href={c.page} target="_blank" rel="noreferrer">{c.title}</a> by {c.by}, {c.url ? <a href={c.url} target="_blank" rel="noreferrer">{c.licence}</a> : c.licence}</li>
        ))}
      </ul>
    </details>
  );
}
