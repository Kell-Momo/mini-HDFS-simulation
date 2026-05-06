\
import os
import json
import shutil
from datetime import datetime
from pathlib import Path
from flask import Flask, render_template, request, redirect, url_for, send_from_directory, flash
from werkzeug.utils import secure_filename

# ============================================================
# CONFIGURATION
# ============================================================

BASE_DIR = Path(__file__).resolve().parent

UPLOAD_DIR = BASE_DIR / "uploads"
RESTORED_DIR = BASE_DIR / "restored"
METADATA_DIR = BASE_DIR / "metadata"
NODES_DIR = BASE_DIR / "nodes"
METADATA_FILE = METADATA_DIR / "files_metadata.json"
REPAIR_LOG_FILE = METADATA_DIR / "repair_log.json"

BLOCK_SIZE = 1024 * 1024  # 1 MB
REPLICATION_FACTOR = 2
DEFAULT_NODES = ["node1", "node2", "node3"]

app = Flask(__name__)
app.secret_key = "change-this-secret-key"


# ============================================================
# INITIALIZATION
# ============================================================

def initialize_project():
    UPLOAD_DIR.mkdir(exist_ok=True)
    RESTORED_DIR.mkdir(exist_ok=True)
    METADATA_DIR.mkdir(exist_ok=True)
    NODES_DIR.mkdir(exist_ok=True)

    for node in DEFAULT_NODES:
        if not (NODES_DIR / f"{node}_down").exists():
            (NODES_DIR / node).mkdir(parents=True, exist_ok=True)

    if not METADATA_FILE.exists():
        save_metadata({})


def load_metadata():
    if not METADATA_FILE.exists():
        return {}
    try:
        with open(METADATA_FILE, "r", encoding="utf-8") as file:
            return json.load(file)
    except json.JSONDecodeError:
        return {}


def save_metadata(metadata):
    with open(METADATA_FILE, "w", encoding="utf-8") as file:
        json.dump(metadata, file, indent=4, ensure_ascii=False)


def load_repair_log():
    if not REPAIR_LOG_FILE.exists():
        return []
    try:
        with open(REPAIR_LOG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError:
        return []


def save_repair_log(log):
    with open(REPAIR_LOG_FILE, "w", encoding="utf-8") as f:
        json.dump(log, f, indent=4, ensure_ascii=False)


def auto_repair(trigger):
    actions = repair_system()
    if not actions:
        return []
    log = load_repair_log()
    log.append({
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "trigger": trigger,
        "actions": actions
    })
    save_repair_log(log)
    return actions


def get_available_nodes():
    if not NODES_DIR.exists():
        return []
    return sorted([
        node.name for node in NODES_DIR.iterdir()
        if node.is_dir() and not node.name.endswith("_down")
    ])


def get_all_nodes_status():
    result = []

    if not NODES_DIR.exists():
        return result

    for node in sorted(NODES_DIR.iterdir()):
        if node.is_dir():
            blocks_count = len([f for f in node.iterdir() if f.is_file()])
            is_down = node.name.endswith("_down")
            result.append({
                "name": node.name,
                "display_name": node.name.replace("_down", "") if is_down else node.name,
                "status": "DOWN" if is_down else "ONLINE",
                "blocks_count": blocks_count
            })

    return result


# ============================================================
# CORE DISTRIBUTED BACKUP LOGIC
# ============================================================

def select_nodes_for_block(nodes, block_index):
    selected = []
    start_index = block_index % len(nodes)

    for i in range(REPLICATION_FACTOR):
        selected.append(nodes[(start_index + i) % len(nodes)])

    return selected


def backup_file(uploaded_file_path, filename):
    nodes = get_available_nodes()

    if len(nodes) < REPLICATION_FACTOR:
        raise RuntimeError("Not enough available nodes for replication.")

    metadata = load_metadata()

    # If file already exists in metadata, remove old blocks first
    if filename in metadata:
        delete_file_blocks(filename)

    file_metadata = {
        "original_filename": filename,
        "block_size": BLOCK_SIZE,
        "replication_factor": REPLICATION_FACTOR,
        "total_blocks": 0,
        "blocks": {}
    }

    block_index = 0

    with open(uploaded_file_path, "rb") as original_file:
        while True:
            data = original_file.read(BLOCK_SIZE)

            if not data:
                break

            block_name = f"{filename}.block_{block_index}"
            selected_nodes = select_nodes_for_block(nodes, block_index)

            for node in selected_nodes:
                node_path = NODES_DIR / node
                block_path = node_path / block_name

                with open(block_path, "wb") as block_file:
                    block_file.write(data)

            file_metadata["blocks"][str(block_index)] = selected_nodes
            block_index += 1

    file_metadata["total_blocks"] = block_index
    metadata[filename] = file_metadata
    save_metadata(metadata)

    return file_metadata


def delete_file_blocks(filename):
    metadata = load_metadata()

    if filename not in metadata:
        return

    info = metadata[filename]

    for block_index in range(info["total_blocks"]):
        block_name = f"{filename}.block_{block_index}"

        for node_dir in NODES_DIR.iterdir():
            if node_dir.is_dir():
                block_path = node_dir / block_name
                if block_path.exists():
                    block_path.unlink()

    metadata.pop(filename, None)
    save_metadata(metadata)


def restore_file(filename):
    metadata = load_metadata()

    if filename not in metadata:
        raise RuntimeError("No metadata found for this file.")

    info = metadata[filename]
    restored_path = RESTORED_DIR / filename

    with open(restored_path, "wb") as restored_file:
        for block_index in range(info["total_blocks"]):
            block_locations = info["blocks"].get(str(block_index), [])
            block_name = f"{filename}.block_{block_index}"

            block_found = False

            for node in block_locations:
                block_path = NODES_DIR / node / block_name

                if block_path.exists():
                    with open(block_path, "rb") as block_file:
                        restored_file.write(block_file.read())

                    block_found = True
                    break

            if not block_found:
                raise RuntimeError(f"Missing block {block_index}. File cannot be restored.")

    return restored_path


def check_system_health():
    metadata = load_metadata()
    report = []

    for filename, info in metadata.items():
        for block_index, locations in info["blocks"].items():
            block_name = f"{filename}.block_{block_index}"
            available_copies = []

            for node in locations:
                block_path = NODES_DIR / node / block_name
                if block_path.exists():
                    available_copies.append(node)

            expected = info["replication_factor"]
            actual = len(available_copies)

            if actual >= expected:
                status = "OK"
                message = "Enough copies available."
            elif actual > 0:
                status = "WARNING"
                message = f"Only {actual}/{expected} copies available."
            else:
                status = "CRITICAL"
                message = "No available copy. This block cannot be repaired."

            report.append({
                "filename": filename,
                "block_index": block_index,
                "expected": expected,
                "actual": actual,
                "available_copies": available_copies,
                "status": status,
                "message": message
            })

    return report


def repair_system():
    metadata = load_metadata()
    nodes = get_available_nodes()
    actions = []

    for filename, info in metadata.items():
        for block_index, locations in list(info["blocks"].items()):
            block_name = f"{filename}.block_{block_index}"

            valid_locations = []
            for node in locations:
                block_path = NODES_DIR / node / block_name
                if block_path.exists():
                    valid_locations.append(node)

            if not valid_locations:
                actions.append({
                    "status": "FAILED",
                    "message": f"{filename} block {block_index}: no available copy."
                })
                continue

            source_node = valid_locations[0]
            source_block_path = NODES_DIR / source_node / block_name

            while len(valid_locations) < info["replication_factor"]:
                target_node = None

                for node in nodes:
                    if node not in valid_locations:
                        target_node = node
                        break

                if not target_node:
                    actions.append({
                        "status": "FAILED",
                        "message": f"{filename} block {block_index}: no available target node."
                    })
                    break

                target_block_path = NODES_DIR / target_node / block_name
                shutil.copy2(source_block_path, target_block_path)
                valid_locations.append(target_node)

                actions.append({
                    "status": "REPAIRED",
                    "message": f"{filename} block {block_index}: copied from {source_node} to {target_node}."
                })

            info["blocks"][str(block_index)] = valid_locations

    save_metadata(metadata)
    return actions


def build_dashboard_data():
    metadata = load_metadata()
    files = []

    for filename, info in metadata.items():
        files.append({
            "filename": filename,
            "total_blocks": info["total_blocks"],
            "replication_factor": info["replication_factor"],
            "blocks": info["blocks"]
        })

    return {
        "files": files,
        "nodes": get_all_nodes_status(),
        "health": check_system_health(),
        "repair_log": load_repair_log()
    }


# ============================================================
# WEB ROUTES
# ============================================================

@app.route("/")
def index():
    data = build_dashboard_data()
    return render_template("index.html", data=data)


@app.route("/upload", methods=["POST"])
def upload():
    if "file" not in request.files:
        flash("No file selected.", "error")
        return redirect(url_for("index"))

    file = request.files["file"]

    if file.filename == "":
        flash("No file selected.", "error")
        return redirect(url_for("index"))

    filename = secure_filename(file.filename)
    saved_path = UPLOAD_DIR / filename
    file.save(saved_path)

    try:
        backup_file(saved_path, filename)
        flash(f"File '{filename}' was backed up successfully.", "success")
    except Exception as error:
        flash(str(error), "error")

    return redirect(url_for("index"))


@app.route("/restore/<filename>")
def restore(filename):
    try:
        restored_path = restore_file(filename)
        flash(f"File '{filename}' restored successfully.", "success")
        return send_from_directory(RESTORED_DIR, restored_path.name, as_attachment=True)
    except Exception as error:
        flash(str(error), "error")
        return redirect(url_for("index"))


@app.route("/delete/<filename>", methods=["POST"])
def delete(filename):
    try:
        delete_file_blocks(filename)
        original_upload = UPLOAD_DIR / filename
        restored_file = RESTORED_DIR / filename

        if original_upload.exists():
            original_upload.unlink()

        if restored_file.exists():
            restored_file.unlink()

        flash(f"File '{filename}' deleted from the distributed backup.", "success")
    except Exception as error:
        flash(str(error), "error")

    return redirect(url_for("index"))


@app.route("/check")
def check():
    data = build_dashboard_data()
    return render_template("check.html", data=data)


@app.route("/simulate-down/<node>", methods=["POST"])
def simulate_down(node):
    node_path = NODES_DIR / node

    if node_path.exists() and node_path.is_dir():
        down_path = NODES_DIR / f"{node}_down"

        if down_path.exists():
            flash(f"{node}_down already exists.", "error")
        else:
            node_path.rename(down_path)
            flash(f"{node} is now simulated as DOWN.", "warning")
            actions = auto_repair(trigger=f"{node} went offline")
            if actions:
                repaired = [a for a in actions if a["status"] == "REPAIRED"]
                failed = [a for a in actions if a["status"] == "FAILED"]
                if repaired:
                    flash(f"Auto-repair: {len(repaired)} block(s) re-replicated to maintain fault tolerance.", "success")
                if failed:
                    flash(f"Auto-repair: {len(failed)} block(s) could not be repaired — not enough healthy nodes.", "error")
            else:
                flash("All blocks are healthy — no repair needed.", "success")
    else:
        flash(f"Node {node} not found.", "error")

    return redirect(url_for("index"))


@app.route("/simulate-up/<node>", methods=["POST"])
def simulate_up(node):
    down_path = NODES_DIR / node

    if not node.endswith("_down"):
        flash("This node is not marked as down.", "error")
        return redirect(url_for("index"))

    original_name = node.replace("_down", "")
    original_path = NODES_DIR / original_name

    if original_path.exists():
        flash(f"{original_name} already exists.", "error")
    else:
        down_path.rename(original_path)
        flash(f"{original_name} is back ONLINE.", "success")
        actions = auto_repair(trigger=f"{original_name} came back online")
        if actions:
            repaired = [a for a in actions if a["status"] == "REPAIRED"]
            if repaired:
                flash(f"Auto-repair: {len(repaired)} block(s) re-replicated onto recovered node.", "success")

    return redirect(url_for("index"))


if __name__ == "__main__":
    initialize_project()
    app.run(debug=True, host="127.0.0.1", port=5000)
