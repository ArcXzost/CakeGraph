# CakePHP 2 + Zed IDE Integration Guide

This document explains the custom files, folders, and configuration changes required to make **Zed (using Intelephense)** fully understand a legacy CakePHP 2 codebase (with a Laravel submodule) running on PHP 7.4. 

This knowledge can be used to improve `cake-kg`, potentially allowing it to auto-generate these IDE helper files when initializing a project.

---

## 1. Bypassing PHP 8.2 Requirements (phpactor)
**The Problem:** Zed's default PHP extension attempts to start `phpactor` for code intelligence. The latest versions of `phpactor` strictly require PHP ^8.2, causing it to crash repeatedly in a PHP 7.4 environment.
**The Solution:** 
1. Prevent Zed from launching it by explicitly defining the language servers in `~/.config/zed/settings.json`:
   ```json
   "languages": {
     "PHP": {
       "language_servers": ["laravel-lsp", "intelephense"]
     }
   }
   ```
2. *(Optional/Fallback)* Rename the bundled `phpactor.phar` inside `~/.local/share/zed/extensions/work/php/` to `.disabled`.

---

## 2. Indexing the Global CakePHP Core
**The Problem:** The CakePHP 2 core lives entirely outside the project workspace (at `/usr/share/php/Cake_2.10/`). Intelephense typically refuses to index absolute paths outside the workspace root for security and scoping reasons, even if added to `intelephense.environment.includePaths`. As a result, classes like `Component`, `Controller`, and `AppModel` show as "Undefined type".

**The Solution:**
1. **The Symlink:** Create a symlink *inside* the project workspace that points to the external core.
   ```bash
   ln -sfn /usr/share/php/Cake_2.10/lib/Cake /var/sites/bizomweb2/cakephp_core_ide
   ```
   *Note: Do not start the symlink name with a dot (e.g., `.ide_cakephp_core`), as Intelephense ignores hidden directories by default.*

2. **The Classmap (`composer.json`):** Create a minimal `composer.json` at the project root strictly for IDE indexing (no packages are actually installed).
   ```json
   {
       "name": "bizom/bizomweb2",
       "type": "project",
       "autoload": {
           "classmap": [
               "app/Controller/",
               "app/Model/",
               "app/View/Helper/",
               "app/Lib/",
               "app/Console/Command/",
               "app/Service/",
               "app/Plugin/AmazonS3/",
               "app/Plugin/lazy_model/",
               "cakephp_core_ide/"
           ],
           "files": [
               "app/Config/bootstrap.php",
               "app/Config/core.php",
               "app/Config/database.php"
           ]
       }
   }
   ```
   *Why this works:* Intelephense recursively scans the `classmap` directories upon startup, bridging the external CakePHP core into the local workspace.

---

## 3. Resolving `ClassRegistry::init()`
**The Problem:** `ClassRegistry::init('Margin')` returns an `Object` or `AppModel` by default, so the IDE doesn't know it actually returns an instance of the `Margin` model.

**The Solution:** 
Create a `.phpstorm.meta.php` file in the project root. Intelephense natively supports PhpStorm metadata.
```php
<?php
namespace PHPSTORM_META {
    override(
        \ClassRegistry::init(0),
        map([
            '' => '@',
        ])
    );
}
```
*Why this works:* This directive tells the IDE that whatever string is passed as the first argument (`0`) is the exact Class Type returned (`@`). 

---

## 4. Resolving Deep Model Associations (`$belongsTo`, `$hasMany`)
**The Problem:** CakePHP 2 creates model properties dynamically at runtime based on arrays (e.g., `$marginModel->Margindetail->Channeldetail`). The IDE has no way to statically analyze this without altering hundreds of model files to add `@property` docblocks.

**The Solution:**
A Python script (`generate_ide_models.py`) parses the `app/Model/` directory using regex to extract association keys from `$belongsTo`, `$hasMany`, etc. It then outputs a single **`_ide_models.php`** file at the project root:

```php
<?php
// Auto-generated IDE helper for CakePHP 2 associations.
namespace {
    exit; // Prevent execution
    
    /**
     * @property Margindetail $Margindetail
     */
    class Margin extends AppModel {}
    
    /**
     * @property Channeldetail $Channeldetail
     */
    class Margindetail extends AppModel {}
}
```
*Why this works:* Intelephense merges class definitions. By redeclaring the classes in the global namespace with the `@property` docblocks, the IDE combines this metadata with the actual source code. This allows full Ctrl+Click navigation through deep association chains without modifying a single project file.

---

## 5. Integrating MCP Servers with Zed
**The Problem:** Hooking up `bugzilla`, `zohomcp`, and `cake-kg` MCP servers to Zed, while avoiding JSON-RPC corruption.

**The Solution:**
Added the servers to `~/.config/zed/settings.json` under `context_servers`:
```json
  "context_servers": {
    "cake-kg": {
      "command": "/home/lohitmajumder/Desktop/CakeGraph/.venv/bin/cake-kg",
      "args": [
        "serve",
        "--db",
        "/var/sites/bizomweb2/.cake-kg/graph.db"
      ]
    },
    "bugzilla": { ... },
    "zohomcp": { ... }
  }
```

**Crucial Fixes for `cake-kg`:**
1. **Absolute DB Path:** Passed `--db /var/sites/bizomweb2/.cake-kg/graph.db` because Zed runs the server from its own root directory. Without this, the MCP server encounters a `Permission denied` error trying to create `.cake-kg` in `/`.
2. **Standard Output Pollution:** Zed communicates via `stdio` and expects pure JSON-RPC. The `cake-kg` CLI was using `rich.console.print` to output a banner (`cake-kg MCP server (transport=stdio)`). This corrupted the JSON stream. We had to comment out the `console.print` in `cake_kg/cli.py` to ensure only JSON is emitted.