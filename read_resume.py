from pathlib import Path
import json
import re


def load_latest_resume_json(
    output_dir: str = "./resumes/extracted"
) -> dict:
    output_path = Path(output_dir)

    json_files = list(output_path.glob("*.json"))

    if not json_files:
        raise FileNotFoundError(
            f"No JSON files found in {output_dir}"
        )

    def version(file):
        match = re.search(r"_(\d+)\.json$", file.name)
        return int(match.group(1)) if match else 0

    latest_file = max(json_files, key=version)

    with open(latest_file, "r", encoding="utf-8") as f:
        return json.load(f)
    
    
print(load_latest_resume_json())




from pathlib import Path
import re


def delete_latest_resume_json(
    output_dir: str = "./resumes/extracted"
) -> str:
    output_path = Path(output_dir)

    json_files = list(output_path.glob("*.json"))

    if not json_files:
        raise FileNotFoundError(
            f"No JSON files found in {output_dir}"
        )

    def version(file):
        match = re.search(r"_(\d+)\.json$", file.name)
        return int(match.group(1)) if match else 0

    latest_file = max(json_files, key=version)

    deleted_file = latest_file.name

    latest_file.unlink()

    return deleted_file