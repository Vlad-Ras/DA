# DA — Производство (Модуль C)

Desktop-приложение сотрудников типографии DA (Electron + React + TypeScript). Взаимодействует с серверной частью по общему REST API (`contracts/openapi.yaml`).

## Требования

- Windows 10/11 (x64) для запуска desktop-приложения и сборки установщика.
- Node.js 20+ и npm 10+.

## Запуск на Windows

1. Распакуйте архив в каталог без кириллицы в пути (например, `C:\DA-Desktop`).
2. Установите зависимости:
   ```cmd
   npm install
   ```
3. Запустите приложение:
   ```cmd
   start-desktop.cmd
   ```
4. Укажите адрес сервера (локальный LAN или защищённый HTTPS) и выполните вход.

## Сборка установщика Windows (NSIS)

```cmd
npm run dist:win
```

Установщик сохраняется в каталог `release/`.

## Проверки

```cmd
npm run typecheck
npm test
npm run build:app
```

## Docker

Сборка образа (включает установку зависимостей, проверку типов, запуск тестов и сборку приложения):

```bash
docker build -t da-desktop .
```

Запуск тестов в контейнере:

```bash
docker run --rm da-desktop npm test
```

Запуск собранного интерфейса на порту `4173`:

```bash
docker run --rm -p 4173:4173 da-desktop
```
