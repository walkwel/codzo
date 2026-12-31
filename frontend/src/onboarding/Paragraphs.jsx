// Text as it was typed: an empty line starts a new paragraph, a single one a new line.
import React from "react";

export default function Paragraphs({ text }) {
  return (text || "")
    .split(/\n{2,}/)
    .filter((p) => p.trim())
    .map((p, i) => (
      <p key={i}>
        {p.split("\n").map((line, j) => (
          <React.Fragment key={j}>
            {j > 0 && <br />}
            {line}
          </React.Fragment>
        ))}
      </p>
    ));
}
