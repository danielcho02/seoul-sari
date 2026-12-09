import argparse
import shutil
import subprocess
import sys
from pathlib import Path

INFRA = Path(__file__).resolve().parent

COMMON_FUNCTIONS = (
    "ExplanationFunction",
    "MigrateFunction",
    "LoadFunction",
    "CollectFunction",
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--common-function",
        choices=COMMON_FUNCTIONS,
    )
    args = parser.parse_args()

    prepare = [
        sys.executable,
        str(INFRA / "prepare_lambda_source.py"),
    ]

    # LoadFunction's refresh_dong_scores reads the same data as the API.
    if args.common_function and args.common_function != "LoadFunction":
        prepare.append("--common-only")

    # 현재 Python과 저장소 내부의 고정된 스크립트만 실행한다.
    subprocess.run(prepare, cwd=INFRA, check=True)  # noqa: S603
    sam_executable = shutil.which("sam")

    if sam_executable is None and sys.platform == "win32":
        sam_executable = shutil.which("C:/Program Files/Amazon/AWSSAMCLI/bin/sam.cmd")

    if sam_executable is None:
        raise RuntimeError("AWS SAM CLI not found in PATH")

    build = [sam_executable, "build"]
    if args.common_function:
        build.extend(
            [
                args.common_function,
                "--build-dir",
                str(INFRA / ".aws-sam" / "partial" / args.common_function),
            ]
        )

    build.extend(
        [
            "--template-file",
            "template.yaml",
            "--no-cached",
        ]
    )

    # 신뢰하는 로컬 SAM CLI와 검증된 Lambda 논리 ID만 사용한다.
    subprocess.run(build, cwd=INFRA, check=True)  # noqa: S603


if __name__ == "__main__":
    main()
