// @vitest-environment node
import { createHash } from 'node:crypto';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createServer, type IncomingMessage, type Server, type ServerResponse } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { downloadFileWithVerify } from './download';

const tempDirs: string[] = [];
const servers: Server[] = [];

function makeTempDir(): string {
  const dir = mkdtempSync(join(tmpdir(), 'da-dl-test-'));
  tempDirs.push(dir);
  return dir;
}

async function startServer(
  handler: (req: IncomingMessage, res: ServerResponse) => void
): Promise<{ url: string; server: Server }> {
  const server = createServer(handler);
  servers.push(server);
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  const addr = server.address();
  if (!addr || typeof addr === 'string') throw new Error('Failed to bind test server');
  return { url: `http://127.0.0.1:${addr.port}/api/v1/files/f1/versions/v1/download`, server };
}

afterEach(async () => {
  while (servers.length) {
    const s = servers.pop();
    if (s) await new Promise<void>((resolve) => s.close(() => resolve()));
  }
  while (tempDirs.length) {
    const d = tempDirs.pop();
    if (d) rmSync(d, { recursive: true, force: true });
  }
});

describe('downloadFileWithVerify — проверка размера и SHA-256 при скачивании и возобновлении', () => {
  const payload = Buffer.from('DA-Production-Layout-Content-'.repeat(400), 'utf8');
  const expectedSha = createHash('sha256').update(payload).digest('hex');

  it('успешно скачивает файл целиком и проверяет размер и SHA-256', async () => {
    const dir = makeTempDir();
    const target = join(dir, 'v1_layout.pdf');
    const { url } = await startServer((_req, res) => {
      res.writeHead(200, {
        'Content-Type': 'application/octet-stream',
        'Content-Length': String(payload.length),
        ETag: `"${expectedSha}"`
      });
      res.end(payload);
    });

    const result = await downloadFileWithVerify({
      url,
      token: 'tok',
      target,
      expectedSize: payload.length,
      expectedSha256: expectedSha
    });

    expect(result.size).toBe(payload.length);
    expect(result.resumed).toBe(false);
    expect(readFileSync(result.path).equals(payload)).toBe(true);
  });

  it('возобновляет скачивание через Range + If-Range и проверяет итоговый размер и SHA-256', async () => {
    const dir = makeTempDir();
    const target = join(dir, 'v1_resumed.pdf');
    const partSize = 2048;
    writeFileSync(`${target}.part`, payload.subarray(0, partSize));

    let receivedRange = '';
    let receivedIfRange = '';
    const { url } = await startServer((req, res) => {
      receivedRange = String(req.headers.range || '');
      receivedIfRange = String(req.headers['if-range'] || '');
      const tail = payload.subarray(partSize);
      res.writeHead(206, {
        'Content-Type': 'application/octet-stream',
        'Content-Range': `bytes ${partSize}-${payload.length - 1}/${payload.length}`,
        'Content-Length': String(tail.length),
        ETag: `"${expectedSha}"`
      });
      res.end(tail);
    });

    const result = await downloadFileWithVerify({
      url,
      token: 'tok',
      target,
      expectedSize: payload.length,
      expectedSha256: expectedSha
    });

    expect(receivedRange).toBe(`bytes=${partSize}-`);
    expect(receivedIfRange).toBe(`"${expectedSha}"`);
    expect(result.resumed).toBe(true);
    expect(result.size).toBe(payload.length);
    expect(readFileSync(result.path).equals(payload)).toBe(true);
    expect(existsSync(`${target}.part`)).toBe(false);
  });

  it('отклоняет повреждённый .part при возобновлении по SHA-256 и удаляет временный файл', async () => {
    const dir = makeTempDir();
    const target = join(dir, 'v1_corrupt_resume.pdf');
    const partSize = 2048;
    const corruptPrefix = Buffer.alloc(partSize, 0x58);
    writeFileSync(`${target}.part`, corruptPrefix);

    const { url } = await startServer((_req, res) => {
      const tail = payload.subarray(partSize);
      res.writeHead(206, {
        'Content-Type': 'application/octet-stream',
        'Content-Range': `bytes ${partSize}-${payload.length - 1}/${payload.length}`,
        'Content-Length': String(tail.length),
        ETag: `"${expectedSha}"`
      });
      res.end(tail);
    });

    await expect(
      downloadFileWithVerify({
        url,
        token: 'tok',
        target,
        expectedSize: payload.length,
        expectedSha256: expectedSha
      })
    ).rejects.toThrow(/SHA-256/);

    expect(existsSync(target)).toBe(false);
    expect(existsSync(`${target}.part`)).toBe(false);
  });

  it('перезапускает загрузку с нуля, если .part больше ожидаемого размера', async () => {
    const dir = makeTempDir();
    const target = join(dir, 'v1_oversized_part.pdf');
    writeFileSync(`${target}.part`, Buffer.alloc(payload.length + 128, 0x41));

    let sawRangeHeader = false;
    const { url } = await startServer((req, res) => {
      if (req.headers.range) sawRangeHeader = true;
      res.writeHead(200, {
        'Content-Type': 'application/octet-stream',
        'Content-Length': String(payload.length),
        ETag: `"${expectedSha}"`
      });
      res.end(payload);
    });

    const result = await downloadFileWithVerify({
      url,
      token: 'tok',
      target,
      expectedSize: payload.length,
      expectedSha256: expectedSha
    });

    expect(sawRangeHeader).toBe(false);
    expect(result.size).toBe(payload.length);
    expect(readFileSync(result.path).equals(payload)).toBe(true);
  });

  it('отклоняет файл при несовпадении ожидаемого размера с ответом сервера', async () => {
    const dir = makeTempDir();
    const target = join(dir, 'v1_wrong_size.pdf');
    const shortData = payload.subarray(0, 1000);
    const { url } = await startServer((_req, res) => {
      res.writeHead(200, {
        'Content-Type': 'application/octet-stream',
        'Content-Length': String(shortData.length),
        ETag: `"${expectedSha}"`
      });
      res.end(shortData);
    });

    await expect(
      downloadFileWithVerify({
        url,
        token: 'tok',
        target,
        expectedSize: payload.length,
        expectedSha256: expectedSha
      })
    ).rejects.toThrow(/Размер файла на сервере/);

    expect(existsSync(target)).toBe(false);
    expect(existsSync(`${target}.part`)).toBe(false);
  });
});
