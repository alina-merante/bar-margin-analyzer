const units = [
  "zero", "uno", "due", "tre", "quattro", "cinque",
  "sei", "sette", "otto", "nove", "dieci", "undici",
  "dodici", "tredici", "quattordici", "quindici",
  "sedici", "diciassette", "diciotto", "diciannove"
];

const tens = [
  "", "", "venti", "trenta", "quaranta", "cinquanta",
  "sessanta", "settanta", "ottanta", "novanta"
];

export function numberToWords(n) {
  if (!Number.isSafeInteger(n) || n < 0 || n >= 1000000)
    return String(n);

  function convert(value) {
    if (value < 20) return units[value];

    if (value < 100) {
      const rest = value % 10;
      let prefix = tens[Math.floor(value / 10)];
      if (rest === 1 || rest === 8) prefix = prefix.slice(0, -1);
      return prefix + (rest ? units[rest] : "");
    }

    if (value < 1000) {
      const hundreds = Math.floor(value / 100);
      const rest = value % 100;
      let prefix = (hundreds === 1 ? "" : units[hundreds]) + "cento";
      if (rest === 8 || (rest >= 80 && rest < 90)) prefix = prefix.slice(0, -1);
      return prefix + (rest ? convert(rest) : "");
    }

    const thousands = Math.floor(value / 1000);
    const rest = value % 1000;
    let multiplier = convert(thousands);
    if (multiplier.endsWith("uno")) {
      multiplier = multiplier.slice(0, -3) + "un";
    }
    return (thousands === 1 ? "mille" : multiplier + "mila")
      + (rest ? convert(rest) : "");
  }

  const word = convert(n);
  return n > 3 && word.endsWith("tre")
    ? word.slice(0, -1) + "é"
    : word;
}

export function bankImportSuccessMessage(count) {
  const sentence = count === 0
    ? "Nessun movimento acquisito."
    : count === 1
      ? "Un movimento acquisito."
      : numberToWords(count) + " movimenti acquisiti.";

  return "Estratto conto importato correttamente. "
    + sentence.charAt(0).toUpperCase() + sentence.slice(1);
}
