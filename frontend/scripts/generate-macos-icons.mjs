import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { JSDOM } from 'jsdom';

const source = readFileSync(new URL('../src/assets/magi-mark.svg', import.meta.url), 'utf8');
const icons = new URL('../src-tauri/icons/', import.meta.url);
const tauri = fileURLToPath(import.meta.resolve('@tauri-apps/cli/tauri.js'));

// The system supplies the shadow. Keep the plate separate from the white face.
const plate = `<path fill="#f5f5f7" d="
  M388 100 H636 C739 100 790 100 841 133 C861 146 878 163 891 183 C924 234 924 285 924 388
  V636 C924 739 924 790 891 841 C878 861 861 878 841 891 C790 924 739 924 636 924
  H388 C285 924 234 924 183 891 C163 878 146 861 133 841 C100 790 100 739 100 636
  V388 C100 285 100 234 133 183 C146 163 163 146 183 133 C234 100 285 100 388 100 Z"/>`;

function artwork(kind) {
  const doc = new JSDOM(source, { contentType: 'image/svg+xml' }).window.document;
  const body = doc.getElementById('body');
  const face = doc.getElementById('face');
  const smile = doc.getElementById('smile');
  if (kind === 'tray') {
    // AppKit tints every opaque pixel, including white. Cut out the face.
    body.setAttribute('d', `${body.getAttribute('d')} ${face.getAttribute('d')}`);
    body.setAttribute('fill-rule', 'evenodd');
    face.remove();
    smile.setAttribute('stroke-width', '56');
    doc.documentElement.setAttribute('viewBox', '52 85 920 920');
    return doc.documentElement.outerHTML;
  }

  const small = kind === 'list';
  if (small) {
    face.setAttribute('stroke', '#000');
    face.setAttribute('stroke-width', '12');
    smile.setAttribute('stroke-width', '58');
    for (const id of ['eye-left', 'eye-right']) {
      const eye = doc.getElementById(id);
      eye.setAttribute('transform', `${eye.getAttribute('transform')} scale(1.04)`);
    }
  }
  // Center the mark's bounds (512, 545). At 16 pt the plate spans 28 of 32 pixels.
  const viewBox = small ? '41 41 942 942' : '0 0 1024 1024';
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${viewBox}" fill="none">
    ${plate}
    <g transform="translate(512 512) scale(${small ? 0.81 : 0.8}) translate(-512 -545)">
      ${doc.documentElement.innerHTML}
    </g>
  </svg>`;
}

function chunk(type, data) {
  const header = Buffer.alloc(8);
  header.write(type);
  header.writeUInt32BE(data.length + header.length, 4);
  return Buffer.concat([header, data]);
}

function output(name, bytes) {
  const path = new URL(name, icons);
  if (process.argv.includes('--check')) {
    if (!readFileSync(path).equals(bytes)) throw new Error(`Stale macOS icon: ${name}`);
  } else {
    writeFileSync(path, bytes);
  }
}

const work = mkdtempSync(join(tmpdir(), 'magi-icons-'));
try {
  function render(kind, sizes) {
    const svg = join(work, `${kind}.svg`);
    writeFileSync(svg, artwork(kind));
    const flags = sizes.flatMap(size => ['--png', String(size)]);
    execFileSync(process.execPath, [tauri, 'icon', svg, '-o', work, ...flags], { stdio: 'inherit' });
  }
  render('tray', [36]);
  render('list', [32]);
  render('app', [64, 128, 256, 512, 1024]);
  const png = size => readFileSync(join(work, `${size}x${size}.png`));

  // Keep the eight PNG representations. Adding legacy 16/32 pt bitmaps
  // makes Finder inset the face again on 1x displays.
  const sizes = { ic11: 32, ic12: 64, ic07: 128, ic08: 256, ic13: 256, ic09: 512, ic14: 512, ic10: 1024 };
  const entries = Object.entries(sizes).map(([type, size]) => chunk(type, png(size)));
  output('icon.icns', chunk('icns', Buffer.concat(entries)));
  output('tray-template-macos.png', png(36));
} finally {
  rmSync(work, { recursive: true, force: true });
}
