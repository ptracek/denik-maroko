# Cestovní deník · Maroko 2026

Deník se staví sám ze sdílených alb ve Fotkách (každou hodinu) a běží na GitHub Pages.

- `albums.json` – odkazy (tokeny) na veřejná sdílená alba, barvy, posun hodin foťáku (`clock_offset_min`)
- `overrides.json` – ruční opravy: místo spaní, nadpis dne
- `data/stories.json` – texty jednotlivých dní
- `scripts/sync.py` – stažení fotek, poloha, dny, trasy → `site/trip.json`
- `site/index.html` – stránka s mapou

Fotky bez GPS (Leica, Kodak) dostanou polohu podle času z fotek z iPhonu.
