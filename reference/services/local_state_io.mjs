import { randomUUID } from "node:crypto";
import { closeSync, mkdirSync, openSync, readSync, renameSync, rmSync, fstatSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";

// Readers must see either the previous complete state or the next complete state.
export function writeJsonAtomic(path, value) {
  mkdirSync(dirname(path), { recursive: true });
  const temporary = `${path}.${process.pid}.${randomUUID()}.tmp`;
  try {
    writeFileSync(temporary, `${JSON.stringify(value, null, 2)}\n`, { encoding: "utf8", flag: "wx" });
    replaceAtomicFile(temporary, path);
  } finally {
    rmSync(temporary, { force: true });
  }
}

// Windows readers/antivirus can briefly hold the destination without sharing
// delete access. Retry the same atomic rename; never unlink a complete state.
export function replaceAtomicFile(temporary, path, {
  rename = renameSync, wait = ms => Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms)
} = {}) {
  for (let attempt = 0; ; attempt++) {
    try { rename(temporary, path); return; }
    catch (error) {
      if (!["EPERM", "EACCES", "EBUSY"].includes(error?.code) || attempt >= 5) throw error;
      wait(20 * (attempt + 1));
    }
  }
}

// Bound the disk read itself; slicing a fully allocated string is not a bound.
export function readUtf8Tail(path, maxBytes = 20 * 1024 * 1024) {
  const requested = Number(maxBytes);
  if (!Number.isSafeInteger(requested) || requested < 1) throw new RangeError("maxBytes must be a positive safe integer.");
  const limit = requested;
  const fd = openSync(path, "r");
  try {
    const size = fstatSync(fd).size;
    const start = Math.max(0, size - limit);
    const buffer = Buffer.alloc(Math.min(size, limit));
    let count = 0;
    while (count < buffer.length) {
      const read = readSync(fd, buffer, count, buffer.length - count, start + count);
      if (!read) break;
      count += read;
    }
    const text = buffer.subarray(0, count).toString("utf8");
    // The first record may start before the selected byte range.
    if (start === 0) return text;
    const preceding = Buffer.alloc(1);
    if (readSync(fd, preceding, 0, 1, start - 1) === 1 && preceding[0] === 10) return text;
    const newline = text.indexOf("\n");
    return newline < 0 ? "" : text.slice(newline + 1);
  } finally {
    closeSync(fd);
  }
}
