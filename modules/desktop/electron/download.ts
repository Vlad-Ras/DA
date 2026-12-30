import { createHash } from 'node:crypto';
import { createReadStream, createWriteStream, existsSync, realpathSync, renameSync, statSync, unlinkSync } from 'node:fs';
import { Readable, Transform } from 'node:stream';
import { pipeline } from 'node:stream/promises';

export const DEFAULT_MAX_DOWNLOAD_BYTES = 5 * 1024 * 1024 * 1024;
export const DEFAULT_DOWNLOAD_IDLE_TIMEOUT_MS = 60000;
export const DEFAULT_DOWNLOAD_MAX_RETRIES = 3;

const SHA256_HEX_RE = /^[0-9a-f]{64}$/;

export function hashFileStream(filePath: string): Promise<string> {
  return new Promise((res, rej) => {
    const hash = createHash('sha256');
    const stream = createReadStream(filePath);
    stream.on('data', (chunk) => hash.update(chunk));
    stream.on('end', () => res(hash.digest('hex')));
    stream.on('error', rej);
  });
}

function safeUnlink(filePath: string): void {
  if (existsSync(filePath)) {
    try {
      unlinkSync(filePath);
    } catch {}
  }
}

function parseContentRange(header: string): { start?: number; end?: number; total: number; unsatisfied: boolean } | null {
  const trimmed = header.trim();
  const partial = trimmed.match(/^bytes\s+(\d+)-(\d+)\/(\d+)$/i);
  if (partial) {
    const start = Number(partial[1]);
    const end = Number(partial[2]);
    const total = Number(partial[3]);
    if (Number.isSafeInteger(start) && Number.isSafeInteger(end) && Number.isSafeInteger(total) && start <= end && end < total) {
      return { start, end, total, unsatisfied: false };
    }
    return null;
  }
  const unsatisfied = trimmed.match(/^bytes\s+\*\/(\d+)$/i);
  if (unsatisfied) {
    const total = Number(unsatisfied[1]);
    if (Number.isSafeInteger(total) && total >= 0) {
      return { total, unsatisfied: true };
    }
  }
  return null;
}

function parseSha256FromEtag(etag: string | null): string | null {
  if (!etag) return null;
  const cleaned = etag.trim().replace(/^W\//i, '').replace(/^"|"$/g, '').toLowerCase();
  return SHA256_HEX_RE.test(cleaned) ? cleaned : null;
}

export interface DownloadWithVerifyOptions {
  url: string;
  token: string | null;
  target: string;
  expectedSize?: number;
  expectedSha256?: string;
  maxDownloadBytes?: number;
  idleTimeoutMs?: number;
  maxRetries?: number;
}

export async function downloadFileWithVerify(
  opts: DownloadWithVerifyOptions
): Promise<{ path: string; size: number; resumed: boolean }> {
  const maxBytes = opts.maxDownloadBytes ?? DEFAULT_MAX_DOWNLOAD_BYTES;
  const idleTimeoutMs = opts.idleTimeoutMs ?? DEFAULT_DOWNLOAD_IDLE_TIMEOUT_MS;
  const maxRetries = opts.maxRetries ?? DEFAULT_DOWNLOAD_MAX_RETRIES;

  let expectedSize: number | undefined;
  if (opts.expectedSize !== undefined) {
    if (!Number.isSafeInteger(opts.expectedSize) || opts.expectedSize < 0 || opts.expectedSize > maxBytes) {
      throw new Error('Некорректный ожидаемый размер скачиваемого файла.');
    }
    expectedSize = opts.expectedSize;
  }

  let normalizedExpectedSha256: string | undefined;
  if (opts.expectedSha256 !== undefined) {
    const cleaned = opts.expectedSha256.trim().toLowerCase();
    if (!SHA256_HEX_RE.test(cleaned)) {
      throw new Error('Некорректная ожидаемая контрольная сумма SHA-256.');
    }
    normalizedExpectedSha256 = cleaned;
  }

  const tempTarget = `${opts.target}.part`;
  let resumed = false;
  let lastError: unknown = null;
  let expectedFinalSize: number | undefined = expectedSize;
  let serverEtagSha256: string | null = null;

  for (let attempt = 0; attempt <= maxRetries; attempt += 1) {
    let existingBytes = existsSync(tempTarget) ? statSync(tempTarget).size : 0;

    if (expectedSize !== undefined && existingBytes > expectedSize) {
      safeUnlink(tempTarget);
      existingBytes = 0;
    }

    if (expectedSize !== undefined && existingBytes === expectedSize && existingBytes > 0) {
      if (normalizedExpectedSha256) {
        const partSha = await hashFileStream(tempTarget);
        if (partSha === normalizedExpectedSha256) {
          resumed = true;
          lastError = null;
          break;
        }
        safeUnlink(tempTarget);
        existingBytes = 0;
      } else {
        resumed = true;
        lastError = null;
        break;
      }
    }

    const headers: Record<string, string> = { Accept: 'application/octet-stream' };
    if (opts.token) headers.Authorization = `Bearer ${opts.token}`;
    if (existingBytes > 0) {
      headers.Range = `bytes=${existingBytes}-`;
      if (normalizedExpectedSha256) {
        headers['If-Range'] = `"${normalizedExpectedSha256}"`;
      }
    }

    const controller = new AbortController();
    let idleTimer: ReturnType<typeof setTimeout> | null = null;
    const resetIdle = () => {
      if (idleTimer) clearTimeout(idleTimer);
      idleTimer = setTimeout(() => controller.abort(), idleTimeoutMs);
    };
    resetIdle();

    try {
      const response = await fetch(opts.url, {
        headers,
        redirect: 'error',
        signal: controller.signal
      });

      const etagSha = parseSha256FromEtag(response.headers.get('etag'));
      if (etagSha) serverEtagSha256 = etagSha;

      if (response.status === 416 && existingBytes > 0) {
        const parsedRange = parseContentRange(response.headers.get('content-range') || '');
        const serverTotal = parsedRange?.total ?? expectedSize;
        if (serverTotal !== undefined && existingBytes === serverTotal) {
          expectedFinalSize = expectedSize ?? serverTotal;
          resumed = true;
          lastError = null;
          break;
        }
        safeUnlink(tempTarget);
        if (attempt === maxRetries) {
          throw new Error('Размер частично скачанного файла не совпадает с файлом на сервере.');
        }
        continue;
      }

      if (!response.ok || !response.body) {
        throw new Error(`Не удалось скачать файл: HTTP ${response.status}`);
      }

      let isPartial = false;
      if (response.status === 206) {
        const parsedRange = parseContentRange(response.headers.get('content-range') || '');
        if (!parsedRange || parsedRange.unsatisfied || parsedRange.start !== existingBytes) {
          safeUnlink(tempTarget);
          throw new Error('Сервер вернул некорректный диапазон Content-Range при возобновлении скачивания.');
        }
        if (expectedSize !== undefined && parsedRange.total !== expectedSize) {
          safeUnlink(tempTarget);
          throw new Error(
            `Размер файла на сервере (${parsedRange.total} байт) не совпадает с ожидаемым (${expectedSize} байт).`
          );
        }
        expectedFinalSize = expectedSize ?? parsedRange.total;
        isPartial = existingBytes > 0;
        if (isPartial) resumed = true;
      } else {
        const contentLengthRaw = response.headers.get('content-length');
        const contentLength = contentLengthRaw !== null ? Number(contentLengthRaw) : undefined;
        if (contentLength !== undefined && Number.isSafeInteger(contentLength) && contentLength >= 0) {
          if (expectedSize !== undefined && contentLength !== expectedSize) {
            safeUnlink(tempTarget);
            throw new Error(
              `Размер файла на сервере (${contentLength} байт) не совпадает с ожидаемым (${expectedSize} байт).`
            );
          }
          expectedFinalSize = expectedSize ?? contentLength;
        }
      }

      let downloadedBytes = isPartial ? existingBytes : 0;
      const limitBytes = expectedFinalSize !== undefined ? Math.min(maxBytes, expectedFinalSize) : maxBytes;

      const limiter = new Transform({
        transform(chunk, _encoding, callback) {
          resetIdle();
          downloadedBytes += chunk.length;
          if (downloadedBytes > maxBytes) {
            callback(new Error('Превышен максимальный допустимый размер скачиваемого файла (5 ГБ).'));
            return;
          }
          if (downloadedBytes > limitBytes) {
            callback(new Error('Размер скачиваемого файла превышает ожидаемый. Файл повреждён.'));
            return;
          }
          callback(null, chunk);
        }
      });

      const nodeStream = Readable.fromWeb(response.body as unknown as import('node:stream/web').ReadableStream);
      const outStream = createWriteStream(tempTarget, { flags: isPartial ? 'a' : 'w', mode: 0o600 });
      await pipeline(nodeStream, limiter, outStream);

      const actualSize = statSync(tempTarget).size;
      if (expectedFinalSize !== undefined && actualSize < expectedFinalSize) {
        throw new Error('Загрузка завершилась неполностью.');
      }
      if (expectedFinalSize !== undefined && actualSize > expectedFinalSize) {
        safeUnlink(tempTarget);
        throw new Error(
          `Размер скачанного файла не совпадает с ожидаемым (${actualSize} вместо ${expectedFinalSize} байт). Файл повреждён.`
        );
      }

      lastError = null;
      break;
    } catch (error) {
      lastError = error;
      const msg = error instanceof Error ? error.message : '';
      const nonRetryable =
        msg.includes('5 ГБ') ||
        msg.includes('HTTP 401') ||
        msg.includes('HTTP 403') ||
        msg.includes('HTTP 404') ||
        msg.includes('не совпадает с ожидаемым') ||
        msg.includes('превышает ожидаемый') ||
        msg.includes('Content-Range');
      if (nonRetryable) {
        if (msg.includes('5 ГБ') || msg.includes('повреждён')) {
          safeUnlink(tempTarget);
        }
        throw error;
      }
      if (attempt === maxRetries) {
        throw new Error(
          'Загрузка прервана из-за обрыва сети. Скачанная часть сохранена — нажмите «Скачать» снова для продолжения.'
        );
      }
    } finally {
      if (idleTimer) clearTimeout(idleTimer);
    }
  }

  if (lastError) throw lastError;

  if (!existsSync(tempTarget)) {
    throw new Error('Временный файл загрузки не найден на диске.');
  }

  const finalSize = statSync(tempTarget).size;
  if (expectedFinalSize !== undefined && finalSize !== expectedFinalSize) {
    safeUnlink(tempTarget);
    throw new Error(
      `Размер скачанного файла не совпадает с ожидаемым (${finalSize} вместо ${expectedFinalSize} байт). Файл повреждён.`
    );
  }

  const shaToVerify = normalizedExpectedSha256 ?? serverEtagSha256;
  if (shaToVerify) {
    const actualSha256 = await hashFileStream(tempTarget);
    if (actualSha256 !== shaToVerify) {
      safeUnlink(tempTarget);
      throw new Error('Контрольная сумма SHA-256 скачанного файла не совпадает. Файл повреждён.');
    }
  }

  try {
    renameSync(tempTarget, opts.target);
  } catch (renameErr) {
    const code = (renameErr as NodeJS.ErrnoException)?.code;
    if (code === 'EBUSY' || code === 'EPERM' || code === 'EACCES') {
      throw new Error('Файл открыт в другой программе. Закройте его в редакторе и повторите скачивание.');
    }
    throw renameErr;
  }

  const realTarget = realpathSync(opts.target);
  const stats = statSync(realTarget);
  return { path: realTarget, size: stats.size, resumed };
}
