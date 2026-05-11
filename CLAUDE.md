# AI Bootstrap Instructions

Before doing any work:
Read:

1. AI_CONTEXT/PROJECT_OVERVIEW.md
2. AI_CONTEXT/ARCHITECTURE.md
3. AI_CONTEXT/CURRENT_STATE.md
4. AI_CONTEXT/CODING_RULES.md

If working on tools:
Read:

- AI_CONTEXT/TOOL_REGISTRY.md

If continuing previous work:
Read latest file in:

- AI_CONTEXT/HANDOFFS/

Rules:

- avoid architectural drift
- preserve modular structure
- keep tools isolated

# Claude Instructions — Frappe MCP

---

## Method Selection — Kaunsa Tool Use Karo

Har task ke liye sabse reliable method pehle try karo. Neeche priority order hai:

**IMPORTANT:** Agar preferred / highest-priority method fail ho jaye, to bina user ki explicit permission ke next method ya alternative approach par switch mat karo.

### 1. Frappe API (`frappe_api`) — **HIGHEST PRIORITY for ERP tasks**

**Use when:** Frappe/ERPNext data read/write, DocType CRUD, reports, filters, submit/cancel docs
**Success rate:** ~99% — direct database, no UI dependency

```
frappe_api → GET/POST/PUT/DELETE doctypes
create_doctype_guided → new doctype banana
```

### 2. Playwright Browser (`browser_*`) — **Web automation**

**Use when:** Web UI forms fill karne ho, button click, login, page navigate, content extract
**Success rate:** ~90% — headless, fast, reliable
**Priority over desktop for web tasks**

```
browser_launch → browser_navigate → browser_click/type → browser_screenshot
```

### 3. Bench Execute (`bench_execute`) — **Terminal commands + BULK operations**

**Use when:** bench commands, migrate, build, custom scripts, shell operations
**ALSO USE FOR:** 5+ records bulk create/update/delete — saves tokens, single call
**Success rate:** ~95% — direct execution

```
bench_execute("bench migrate"), bench_execute("bench build --app erpnext")
```

**Bulk pattern (5+ records hamesha yahi use karo):**

```python
# Single bench_execute call — 100 records bhi 1 call mein
items = frappe.get_all('Item', fields=['name'])
for item in items:
    doc = frappe.get_doc('Item', item['name'])
    doc.save(ignore_permissions=True)
frappe.db.commit()
```

**RULE: Records >= 5 → bench_execute loop. Records < 5 → frappe_api.**

### 4. Desktop Control (`desktop_*`) — **Last resort for GUI tasks**

**Use when:** Desktop app open karna ho, ya koi kaam sirf GUI se ho sake
**Success rate:** ~80% — depends on display/window state

```
desktop_open_app → desktop_screenshot → desktop_click → desktop_type
```

### 5. File Manager (`read_file`, `write_file`) — **Direct file operations**

**Use when:** Config files, Python/JS files read/write karne ho
**Success rate:** ~99%

---

### Quick Decision Table

| Task                          | Best Method                |
| ----------------------------- | -------------------------- |
| Frappe doc create/read/update | `frappe_api`               |
| ERP form submit/cancel        | `frappe_api`               |
| Web page automation           | `playwright`               |
| App open karna                | `desktop_open_app`         |
| Screenshot lena               | `desktop_screenshot`       |
| Bench command run             | `bench_execute`            |
| File read/write               | `read_file` / `write_file` |
| Logs dekhna                   | `get_logs`                 |

---

## Desktop App Commands (Verified)

`desktop_open_app` mein sirf yahi commands use karo. **Guess mat karo.**

### Browsers

| App           | Command         |
| ------------- | --------------- |
| Firefox       | `firefox`       |
| Google Chrome | `google-chrome` |
| Brave Browser | `brave-browser` |

### Communication

| App                               | Command           |
| --------------------------------- | ----------------- |
| Teams (Microsoft Teams for Linux) | `teams-for-linux` |
| Thunderbird (Email)               | `thunderbird`     |
| Outlook                           | `outlook`         |

### Office / Productivity

| App                        | Command                 |
| -------------------------- | ----------------------- |
| LibreOffice (start center) | `libreoffice`           |
| LibreOffice Writer         | `libreoffice --writer`  |
| LibreOffice Calc           | `libreoffice --calc`    |
| LibreOffice Impress        | `libreoffice --impress` |
| LibreOffice Draw           | `libreoffice --draw`    |
| Text Editor (gedit)        | `gedit`                 |
| Calculator                 | `gnome-calculator`      |
| Calendar                   | `gnome-calendar`        |

### System & Files

| App              | Command                |
| ---------------- | ---------------------- |
| Files (Nautilus) | `nautilus`             |
| Terminal         | `gnome-terminal`       |
| System Monitor   | `gnome-system-monitor` |
| Settings         | `gnome-control-center` |
| Disk Utility     | `gnome-disks`          |

### Media

| App               | Command     |
| ----------------- | ----------- |
| VLC               | `vlc`       |
| Videos (Totem)    | `totem`     |
| Rhythmbox (Music) | `rhythmbox` |
| Shotwell (Photos) | `shotwell`  |
| Cheese (Camera)   | `cheese`    |

### Utilities

| App                      | Command            |
| ------------------------ | ------------------ |
| Document Scanner         | `simple-scan`      |
| Remmina (Remote Desktop) | `remmina`          |
| Transmission (Torrent)   | `transmission-gtk` |
| Archive Manager          | `file-roller`      |

### Games

| App                   | Command          |
| --------------------- | ---------------- |
| Mahjongg              | `gnome-mahjongg` |
| Mines                 | `gnome-mines`    |
| Solitaire (AisleRiot) | `sol`            |
| Sudoku                | `gnome-sudoku`   |

---

## Desktop Folder (~/Desktop/)

Sirf project folders hain, koi app launcher nahi:

```
academy_library   laptop_data              scientific_calculator
automation        local-marketplace-final  taskflow
ecommerce-web     offline_translator       test-vue-app
frappe_docker     projects                 vendorhub-v2
keys_secrets      scientific_calc          webdev_shorts_autopilot
```

Apps system PATH `/usr/bin/` aur `/snap/bin/` mein hain.

---

## Coordinate-Based UI Interaction

App already open ho aur coordinates se interact karna ho:

1. `desktop_screenshot()` — screenshot lo, window position note karo
2. `desktop_click(x, y)` — image coords + window offset = absolute coords
3. `desktop_type("text")` — focused field mein type karo
4. `desktop_key("ctrl+c")` — keyboard shortcuts

**Example:** bar says `x=0, y=27`, image point `(200, 150)`:
→ `desktop_click(0+200, 27+150)` = `desktop_click(200, 177)`

---

## Keyboard Shortcuts (Global)

| Shortcut           | Action             |
| ------------------ | ------------------ |
| `Shift + -`        | Underscore `_`     |
| `Ctrl + A`         | Select all         |
| `Ctrl + C`         | Copy               |
| `Ctrl + V`         | Paste              |
| `Ctrl + X`         | Cut                |
| `Ctrl + Shift + I` | Inspect element    |
| `Ctrl + Shift + R` | Hard reload        |
| `Ctrl + T`         | New tab            |
| `Ctrl + Shift + T` | Reopen closed tab  |
| `Ctrl + N`         | New window         |
| `Ctrl + Shift + N` | New private window |
| `Ctrl + W`         | Close tab          |
| `Ctrl + L`         | Focus address bar  |
| `Ctrl + F`         | Find on page       |
| `Alt + Tab`        | Switch app/window  |
| `Tab`              | Next field         |
| `Shift + Tab`      | Previous field     |

## Keyboard Shortcuts (Frappe/ERPNext)

| Shortcut    | Action                |
| ----------- | --------------------- |
| `Shift + D` | Duplicate current doc |
| `Ctrl + Y`  | Customize form        |
| `Ctrl + K`  | Awesome Bar / Search  |
| `Ctrl + G`  | Global search         |
| `Ctrl + S`  | Save doc              |
| `Esc`       | Close dialog/modal    |
| `Alt + ←`   | Go back               |
| `Alt + →`   | Go forward            |

---

## Docker Container Start Process (Frappe DevContainer)

```bash
# Step 1: Go to devcontainer directory
cd ~/Desktop/frappe_docker/.devcontainer/

# Step 2: Start containers
docker-compose up -d
```

**Expected containers:**

- `devcontainer_frappe_1`
- `devcontainer_mariadb_1`
- `devcontainer_redis-cache_1`
- `devcontainer_redis-queue_1`

```bash
# Step 3: Verify
docker ps

# Step 4: Enter Frappe container
docker exec -it devcontainer_frappe_1 bash

# Step 5: Go to bench
cd /workspace/development/erp-bench or frappe-bench

# Step 6: ALWAYS use Node v24 for erp-bench and v18 for frapp-bench
nvm use 24

# Step 7: Start bench
bench start
```

> **RULE:** `nvm use 24` pehle, tabhi `bench start`. Warna asset build fail, Vite errors, npm conflicts.

---

## MariaDB Access

```bash
docker exec -it devcontainer_mariadb_1 bash
mysql -u root -p123
```
