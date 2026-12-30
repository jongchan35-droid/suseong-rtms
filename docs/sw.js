const CACHE_PREFIX = "suseong-rtms-";
const CACHE_NAME = "suseong-rtms-20261230232510-967507";
const APP_SHELL_URLS = [
  "./",
  "./index.html",
  "./manifest.webmanifest",
  "./icons/icon-180.png",
  "./icons/icon-192.png",
  "./icons/icon-512.png"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE_NAME)
      .then((cache) => cache.addAll(APP_SHELL_URLS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key.startsWith(CACHE_PREFIX) && key !== CACHE_NAME)
            .map((key) => caches.delete(key))
        )
      )
      .then(() => self.clients.claim())
  );
});

async function networkFirst(request, canonicalCacheUrl) {
  const cache = await caches.open(CACHE_NAME);
  try {
    const freshResponse = await fetch(request, { cache: "no-store" });
    if (freshResponse && freshResponse.ok) {
      await cache.put(canonicalCacheUrl, freshResponse.clone());
    }
    return freshResponse;
  } catch (err) {
    const cached = await cache.match(canonicalCacheUrl);
    if (cached) {
      return cached;
    }
    throw err;
  }
}

async function cacheFirst(request) {
  const cache = await caches.open(CACHE_NAME);
  const cached = await cache.match(request);
  if (cached) {
    return cached;
  }
  const fresh = await fetch(request);
  if (fresh && fresh.ok) {
    await cache.put(request, fresh.clone());
  }
  return fresh;
}

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") {
    return;
  }

  const reqUrl = new URL(event.request.url);
  if (reqUrl.origin !== self.location.origin) {
    return;
  }

  // 1. 일일 실거래 데이터 JSON은 반드시 Network-First (쿼리 ?t=... 제거한 정규 URL로 오프라인 캐시)
  if (reqUrl.pathname.endsWith("/data/dashboard_data.json")) {
    const canonicalDataUrl = new URL("./data/dashboard_data.json", self.registration.scope).href;
    event.respondWith(networkFirst(event.request, canonicalDataUrl));
    return;
  }

  // 2. HTML 내비게이션 / index.html은 반드시 Network-First
  if (
    event.request.mode === "navigate" ||
    reqUrl.pathname.endsWith("/") ||
    reqUrl.pathname.endsWith("/index.html")
  ) {
    const canonicalHtmlUrl = new URL("./index.html", self.registration.scope).href;
    event.respondWith(networkFirst(event.request, canonicalHtmlUrl));
    return;
  }

  // 3. 아이콘·매니페스트 등 정적 리소스는 Cache-First
  event.respondWith(cacheFirst(event.request));
});
