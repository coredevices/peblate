"""Repository-backed font assets, independent of Django and Weblate."""

import hashlib
import json
import os
from pathlib import Path


class AssetStore:
    def __init__(self, root, git, lock):
        self.root = Path(root).resolve()
        self.git = git
        self.lock = lock

    def path(self, relative):
        path = self.root / relative
        if not path.resolve().is_relative_to(self.root):
            raise ValueError("Asset path must stay inside the translation repository.")
        return path

    def mapping(self, catalog, code):
        path = self.path(Path(catalog).with_name("lang_map.json"))
        if path.exists():
            return json.loads(path.read_text())
        return {
            "strings": {
                "lang": Path(catalog).parent.name,
                "name": "STRINGS",
                "file": Path(catalog).name,
            },
            "fonts": [],
            "images": [],
        }

    def resource(self, catalog, name):
        return self.path(Path(catalog).parent / name)

    def _commit(self, contents, message):
        # Caller holds Weblate's repository lock across read, write, and commit.
        changed = {
            name: data
            for name, data in contents.items()
            if (data is None and self.path(name).exists())
            or (
                data is not None
                and (
                    not self.path(name).exists() or self.path(name).read_bytes() != data
                )
            )
        }
        if not changed:
            return False
        names = sorted(changed)
        if self.git(["status", "--porcelain", "--", *names]).strip():
            raise ValueError(
                "These font files have uncommitted changes. Resolve them before uploading again."
            )
        previous = {
            name: self.path(name).read_bytes() if self.path(name).exists() else None
            for name in names
        }
        try:
            for name, data in changed.items():
                path = self.path(name)
                if data is None:
                    path.unlink()
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
            self.git(["add", "--all", "--", *names])
            # --only keeps unrelated staged translations out of this asset commit.
            self.git(["commit", "--only", "-m", message, "--", *names])
        except Exception:
            self.git(["reset", "--", *names])
            for name, data in previous.items():
                path = self.path(name)
                if data is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(data)
            raise
        return True

    def ensure_mapping(self, catalog, code):
        with self.lock:
            mapping = self.mapping(catalog, code)
            if self.path(Path(catalog).with_name("lang_map.json")).exists():
                return mapping
            self._commit(
                {str(Path(catalog).with_name("lang_map.json")): self.encode(mapping)},
                f"Initialize {code} language-pack resources",
            )
            return mapping

    @staticmethod
    def encode(mapping):
        return (json.dumps(mapping, ensure_ascii=False, indent=2) + "\n").encode()

    def unused_assets(self, catalog, mapping):
        """Find tracked, unused font assets in this locale after a mapping change.

        Other languages can reference this locale's files. Only Git-tracked fonts,
        hashed licenses and resources from the old map are eligible for removal.
        """
        map_path = Path(catalog).with_name("lang_map.json")
        maps = set(
            filter(
                None, self.git(["ls-files", "-z", "--", "*/lang_map.json"]).split("\0")
            )
        )
        maps.update(
            str(path.relative_to(self.root))
            for path in self.root.glob("*/lang_map.json")
        )
        maps.add(str(map_path))
        referenced = set()
        for name in maps:
            resource_map = (
                mapping
                if name == str(map_path)
                else json.loads(self.path(name).read_text())
            )
            for entry in resource_map.get("fonts", []):
                for key in ("file", "license", "characterList"):
                    if entry.get(key):
                        referenced.add(self.resource(Path(name), entry[key]).resolve())
                if entry.get("file") and not entry.get("license"):
                    licenses = list(self.path(Path(name).parent).glob("LICENSE*"))
                    if len(licenses) == 1:
                        referenced.add(licenses[0].resolve())
        folder = self.path(Path(catalog).parent)
        tracked = set(
            filter(
                None,
                self.git(["ls-files", "-z", "--", str(Path(catalog).parent)]).split(
                    "\0"
                ),
            )
        )
        candidates = {
            name
            for name in tracked
            if Path(name).suffix.lower() in (".ttf", ".otf", ".ttc", ".license")
        }
        old = self.mapping(catalog, "")
        for entry in old.get("fonts", []):
            for key in ("file", "license", "characterList"):
                if entry.get(key):
                    path = self.resource(catalog, entry[key])
                    name = str(path.relative_to(self.root))
                    if name in tracked:
                        candidates.add(name)
        return {
            name: None
            for name in sorted(candidates)
            if self.path(name).is_file()
            and not self.path(name).is_symlink()
            and self.path(name).resolve().is_relative_to(folder.resolve())
            and self.path(name).resolve() not in referenced
        }

    def upload(self, catalog, code, slot, font, license_data, font_name, license_name):
        with self.lock:
            font_path = str(
                Path(catalog).parent / (hashlib.sha256(font).hexdigest() + ".ttf")
            )
            license_path = str(
                Path(catalog).parent
                / (hashlib.sha256(license_data).hexdigest() + ".license")
            )
            folder = self.path(Path(catalog).parent)
            entry = {
                "name": slot,
                "file": os.path.relpath(self.path(font_path), folder),
                "license": os.path.relpath(self.path(license_path), folder),
                "extended": True,
                "original_name": Path(font_name).name,
                "license_original_name": Path(license_name).name,
            }
            mapping = self.mapping(catalog, code)
            previous = next(
                (item for item in mapping["fonts"] if item["name"] == slot), None
            )
            # A size tuned for this font still applies when the same font is uploaded
            # again, for example with a new license; a different font starts afresh.
            if (
                previous
                and previous.get("pixelHeight")
                and previous.get("file")
                and (folder / previous["file"]).resolve()
                == self.path(font_path).resolve()
            ):
                entry["pixelHeight"] = previous["pixelHeight"]
            mapping["fonts"] = sorted(
                [item for item in mapping["fonts"] if item["name"] != slot] + [entry],
                key=lambda item: item["name"],
            )
            self._commit(
                {
                    **self.unused_assets(catalog, mapping),
                    font_path: font,
                    license_path: license_data,
                    str(Path(catalog).with_name("lang_map.json")): self.encode(mapping),
                },
                f"Update {code} font for {slot}",
            )
            return entry

    def install_prepared(self, catalog, folder, *, language=None):
        """Commit reviewed fonts and a just-created catalog together under Weblate's lock."""
        folder = Path(folder)
        with self.lock:
            mapping = self.mapping(catalog, Path(catalog).parent.name)
            if language:
                mapping["strings"]["lang"] = language
            mapping["fonts"] = json.loads((folder / "fonts.json").read_text())
            contents = self.unused_assets(catalog, mapping)
            for entry in mapping["fonts"]:
                for key in ("file", "license", "characterList"):
                    if entry.get(key):
                        source = folder / entry[key]
                        if not source.resolve().is_relative_to(folder.resolve()):
                            raise ValueError("Invalid prepared asset path.")
                        contents[str(Path(catalog).parent / entry[key])] = (
                            source.read_bytes()
                        )
            contents[str(Path(catalog).with_name("lang_map.json"))] = self.encode(
                mapping
            )
            # The native post-add signal runs after writing the catalog, before its
            # first Git commit. Remove it temporarily so _commit can atomically
            # include it and restore a clean checkout on failure.
            catalog_path = self.path(catalog)
            if self.git(["ls-files", "--", str(catalog)]).strip():
                raise ValueError("The language catalog already exists in Git.")
            contents[str(catalog)] = catalog_path.read_bytes()
            catalog_path.unlink()
            self._commit(
                contents, f"Create {Path(catalog).parent.name} with reviewed fonts"
            )

    def snapshot(self, catalog, code, folder):
        """Copy a consistent build input under the repository lock; caches stay elsewhere."""
        with self.lock:
            mapping = self.mapping(catalog, code)
            folder.mkdir(parents=True)
            (folder / "tintin.po").write_bytes(self.path(catalog).read_bytes())
            mapping["strings"]["file"] = "tintin.po"
            licenses = sorted(self.path(Path(catalog).parent).glob("LICENSE*"))
            for entry in mapping["fonts"]:
                if not entry.get("file"):
                    continue
                if not entry.get("license") and len(licenses) == 1:
                    entry["license"] = licenses[0].name
                if (
                    not entry.get("license")
                    or not self.resource(catalog, entry["license"]).is_file()
                ):
                    raise ValueError(
                        "Upload each custom font with its license before building a pack."
                    )
                for key in ("file", "license", "characterList"):
                    if entry.get(key):
                        source = self.resource(catalog, entry[key])
                        # Keep distinct filenames even for arbitrary imported resource maps.
                        name = (
                            hashlib.sha256(source.read_bytes()).hexdigest()
                            + source.suffix
                        )
                        (folder / name).write_bytes(source.read_bytes())
                        entry[key] = name
            (folder / "lang_map.json").write_bytes(self.encode(mapping))
