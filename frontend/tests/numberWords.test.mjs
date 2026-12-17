import test from "node:test";
import assert from "node:assert/strict";
import {
  numberToWords,
  bankImportSuccessMessage
} from "../src/numberWords.js";

const cases = [
  [
    0,
    "zero"
  ],
  [
    3,
    "tre"
  ],
  [
    13,
    "tredici"
  ],
  [
    113,
    "centotredici"
  ],
  [
    213,
    "duecentotredici"
  ],
  [
    1013,
    "milletredici"
  ],
  [
    21113,
    "ventunmilacentotredici"
  ],
  [
    999999,
    "novecentonovantanovemilanovecentonovantanove"
  ],
  [
    1,
    "uno"
  ],
  [
    21,
    "ventuno"
  ],
  [
    23,
    "ventitré"
  ],
  [
    33,
    "trentatré"
  ],
  [
    103,
    "centotré"
  ],
  [
    123,
    "centoventitré"
  ],
  [
    203,
    "duecentotré"
  ],
  [
    223,
    "duecentoventitré"
  ],
  [
    1003,
    "milletré"
  ],
  [
    1023,
    "milleventitré"
  ],
  [
    21000,
    "ventunmila"
  ],
  [
    23000,
    "ventitremila"
  ],
  [
    28,
    "ventotto"
  ],
  [
    101,
    "centouno"
  ],
  [
    108,
    "centotto"
  ],
  [
    180,
    "centottanta"
  ],
  [
    1000,
    "mille"
  ],
  [
    2000,
    "duemila"
  ],
  [
    5000,
    "cinquemila"
  ]
];

for (const [number, expected] of cases) {
  test(`numberToWords: ${number}`, () => {
    assert.equal(numberToWords(number), expected);
  });
}

test("Invalid numbers preserve the existing fallback", () => {
  for (const value of [-1, 1000000, 1.5, true]) {
    assert.equal(numberToWords(value), String(value));
  }
});

test("Bank import success messages", () => {
  assert.equal(
    bankImportSuccessMessage(0),
    "Estratto conto importato correttamente. Nessun movimento acquisito."
  );
  assert.equal(
    bankImportSuccessMessage(1),
    "Estratto conto importato correttamente. Un movimento acquisito."
  );
  assert.equal(
    bankImportSuccessMessage(23),
    "Estratto conto importato correttamente. Ventitré movimenti acquisiti."
  );
});
