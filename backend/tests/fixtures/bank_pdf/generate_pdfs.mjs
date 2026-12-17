// Genera PDF sintetici con testo nativo (selezionabile) tramite pdf-lib.
// Uso: node generate_pdfs.mjs <specifica.json> <cartella_output>
//
// La specifica è un oggetto { "nome.pdf": { pages: [...] } }. Ogni pagina ha
// width, height, items (testo con coordinate dall'alto) e, facoltativamente,
// images (immagini raster senza testo, per simulare scansioni).
import { createRequire } from "node:module";
import { readFileSync, writeFileSync } from "node:fs";
import { deflateSync } from "node:zlib";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const pdfLibPath =
  process.env.PDF_LIB_PATH ||
  resolve(here, "../../../../frontend/node_modules/pdf-lib");
const { PDFDocument, StandardFonts } = require(pdfLibPath);

const CRC_TABLE = Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});

function crc32(buffer) {
  let c = 0xffffffff;
  for (const byte of buffer) c = CRC_TABLE[(c ^ byte) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

function pngChunk(type, data) {
  const body = Buffer.concat([Buffer.from(type, "ascii"), data]);
  const length = Buffer.alloc(4);
  length.writeUInt32BE(data.length);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(body));
  return Buffer.concat([length, body, crc]);
}

// PNG in scala di grigi a bande: simula la pagina di una scansione.
function stripedPng(width, height) {
  const rows = [];
  for (let y = 0; y < height; y += 1) {
    const row = Buffer.alloc(width + 1);
    const value = Math.floor(y / 4) % 2 === 0 ? 235 : 40;
    row.fill(value, 1);
    rows.push(row);
  }
  const header = Buffer.alloc(13);
  header.writeUInt32BE(width, 0);
  header.writeUInt32BE(height, 4);
  header[8] = 8;
  header[9] = 0;
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    pngChunk("IHDR", header),
    pngChunk("IDAT", deflateSync(Buffer.concat(rows))),
    pngChunk("IEND", Buffer.alloc(0)),
  ]);
}

async function buildDocument(definition) {
  const doc = await PDFDocument.create();
  const regular = await doc.embedFont(StandardFonts.Helvetica);
  const bold = await doc.embedFont(StandardFonts.HelveticaBold);
  for (const spec of definition.pages) {
    const page = doc.addPage([spec.width ?? 595, spec.height ?? 842]);
    const pageHeight = page.getHeight();
    for (const image of spec.images ?? []) {
      const embedded = await doc.embedPng(stripedPng(image.w, image.h));
      page.drawImage(embedded, {
        x: image.x,
        y: pageHeight - image.y - image.h,
        width: image.w,
        height: image.h,
      });
    }
    for (const item of spec.items ?? []) {
      const font = item.bold ? bold : regular;
      const size = item.size ?? 9;
      let x = item.x;
      if (item.align === "right") {
        x = item.x - font.widthOfTextAtSize(item.text, size);
      }
      page.drawText(item.text, { x, y: pageHeight - item.y - size, size, font });
    }
  }
  return doc.save();
}

const [specPath, outputDir] = process.argv.slice(2);
if (!specPath || !outputDir) {
  console.error("Uso: node generate_pdfs.mjs <specifica.json> <cartella_output>");
  process.exit(2);
}

const specification = JSON.parse(readFileSync(specPath, "utf8"));
for (const [name, definition] of Object.entries(specification)) {
  writeFileSync(join(outputDir, name), await buildDocument(definition));
}
