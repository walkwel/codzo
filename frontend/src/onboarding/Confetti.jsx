// A short shower of confetti over whatever box it is put in: a form sent, a day walked through.
import React from "react";

const PIECES = Array.from({ length: 36 }, (_, i) => ({
  "--x": `${(i * 37) % 100}%`,
  "--d": `${((i * 13) % 20) / 10}s`,
  "--t": `${3 + ((i * 7) % 20) / 10}s`,
  "--r": `${(i * 47) % 360}deg`,
  "--c": ["#eacb86", "#9d9af6", "#ffffff", "#13a57a", "#4d48df", "#dcb258"][i % 6],
}));

export default function Confetti() {
  return (
    <div className="ob-confetti" aria-hidden="true">
      {PIECES.map((style, i) => (
        <i key={i} style={style} />
      ))}
    </div>
  );
}
