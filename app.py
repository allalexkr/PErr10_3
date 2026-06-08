from flask import Flask, render_template, request, jsonify, send_file
import threading
import os
import time
import uuid
from pathlib import Path
from typing import Any

from openai import OpenAI
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)

# Базовая папка проекта
BASE_DIR = Path(__file__).resolve().parent

# Папка для сгенерированных видео
VIDEO_DIR = BASE_DIR / "generated_videos"
VIDEO_DIR.mkdir(exist_ok=True)

# Тип одной задачи
TaskState = dict[str, Any]

# Хранилище состояния задач
tasks: dict[str, TaskState] = {}

# Lock для безопасного доступа к tasks из разных потоков
tasks_lock = threading.Lock()


def update_task(task_id: str, **kwargs: Any) -> None:
    """Безопасное обновление задачи"""
    with tasks_lock:
        if task_id not in tasks:
            tasks[task_id] = {}

        tasks[task_id].update(kwargs)


def get_task(task_id: str) -> TaskState | None:
    """Безопасное получение копии задачи"""
    with tasks_lock:
        task = tasks.get(task_id)

        if task is None:
            return None

        return dict(task)


def generate_video_with_progress(prompt: str, task_id: str) -> None:
    """Генерация видео с отслеживанием прогресса"""

    api_key = os.getenv("API_KEY")

    if not api_key:
        update_task(
            task_id,
            status="error",
            progress=0,
            message="API_KEY не найден в .env",
            video_id=None,
        )
        return

    client = OpenAI(
        api_key=api_key,
        base_url="https://api.proxyapi.ru/openai/v1",
    )

    try:
        video = client.videos.create(
            model="sora-2",
            prompt=prompt,
            seconds="4",
            extra_headers={
                "Content-Type": "application/json"
            },
        )

        update_task(
            task_id,
            status="started",
            progress=0,
            message="Генерация видео началась",
            video_id=video.id,
        )

        # Опрос статуса генерации
        while video.status in ("in_progress", "queued"):
            time.sleep(5)

            video = client.videos.retrieve(video.id)
            progress = getattr(video, "progress", 0) or 0

            # ВАЖНО:
            # Если API уже вернул completed/failed,
            # не записываем это состояние здесь.
            # Сначала выйдем из цикла и обработаем ниже.
            if video.status not in ("in_progress", "queued"):
                break

            status_text = "В очереди" if video.status == "queued" else "Обработка"

            update_task(
                task_id,
                status=video.status,
                progress=progress,
                message=status_text,
                video_id=video.id,
            )

        # Если генерация упала
        if video.status == "failed":
            message = getattr(
                getattr(video, "error", None),
                "message",
                "Генерация видео не удалась",
            )

            update_task(
                task_id,
                status="failed",
                progress=100,
                message=message,
                video_id=video.id,
            )
            return

        # Если генерация завершилась успешно — начинаем скачивание
        update_task(
            task_id,
            status="downloading",
            progress=95,
            message="Скачивание видео...",
            video_id=video.id,
        )

        try:
            content = client.videos.download_content(video.id, variant="video")

            video_path = VIDEO_DIR / f"video_{task_id}.mp4"
            content.write_to_file(str(video_path))

            # Проверяем, что файл действительно создан
            if not video_path.exists():
                raise RuntimeError("Файл не был создан после сохранения")

            update_task(
                task_id,
                status="completed",
                progress=100,
                message="Генерация завершена",
                video_id=video.id,
                video_path=str(video_path),
            )

            print("Видео сохранено:", video_path)

        except Exception as download_error:
            update_task(
                task_id,
                status="error",
                progress=95,
                message=f"Ошибка при скачивании: {str(download_error)}",
                video_id=video.id,
            )
            return

    except Exception as e:
        update_task(
            task_id,
            status="error",
            progress=0,
            message=f"Ошибка: {str(e)}",
            video_id=None,
        )


@app.route("/")
def index():
    """Главная страница"""
    return render_template("index.html")


@app.route("/generate", methods=["POST"])
def generate():
    """Запуск генерации видео"""

    data = request.get_json(silent=True) or {}
    prompt = data.get("prompt", "").strip()

    if not prompt:
        return jsonify({"error": "Промпт не может быть пустым"}), 400

    task_id = str(uuid.uuid4())

    update_task(
        task_id,
        status="queued",
        progress=0,
        message="Задача поставлена в очередь",
        video_id=None,
    )

    thread = threading.Thread(
        target=generate_video_with_progress,
        args=(prompt, task_id),
        daemon=True,
    )
    thread.start()

    return jsonify({"task_id": task_id})


@app.route("/status/<task_id>")
def status(task_id: str):
    """Получение статуса задачи"""

    task = get_task(task_id)

    if task is None:
        return jsonify({"error": "Задача не найдена"}), 404

    return jsonify(task)


@app.route("/download/<task_id>")
def download(task_id: str):
    """Скачивание готового видео"""

    task = get_task(task_id)

    if task is None:
        return jsonify({"error": "Задача не найдена"}), 404

    video_path_value = task.get("video_path")

    # Если video_path почему-то не записался, пробуем найти файл вручную
    if not video_path_value:
        possible_paths = [
            VIDEO_DIR / f"video_{task_id}.mp4",
            BASE_DIR / f"video_{task_id}.mp4",
        ]

        found_path: Path | None = None

        for path in possible_paths:
            if path.exists():
                found_path = path
                break

        if found_path is None:
            return jsonify({
                "error": "Путь к видео не найден",
                "task_id": task_id,
                "status": task.get("status"),
                "message": task.get("message", "Ожидание..."),
                "expected_paths": [str(path) for path in possible_paths],
                "cwd": os.getcwd(),
                "task": task,
            }), 400

        video_path = found_path

        update_task(
            task_id,
            status="completed",
            progress=100,
            message="Генерация завершена",
            video_path=str(video_path),
        )

        # Обновляем локальную копию task без риска None
        task["status"] = "completed"
        task["progress"] = 100
        task["message"] = "Генерация завершена"
        task["video_path"] = str(video_path)

    else:
        video_path = Path(str(video_path_value))

    if not video_path.exists():
        return jsonify({
            "error": "Файл не найден на диске",
            "task_id": task_id,
            "video_path": str(video_path),
            "status": task.get("status"),
            "message": task.get("message", "Ожидание..."),
            "cwd": os.getcwd(),
            "task": task,
        }), 404

    try:
        return send_file(
            str(video_path),
            as_attachment=True,
            download_name=f"video_{task_id}.mp4",
            mimetype="video/mp4",
        )
    except Exception as e:
        return jsonify({
            "error": f"Ошибка при отправке файла: {str(e)}",
            "task_id": task_id,
            "video_path": str(video_path),
        }), 500


if __name__ == "__main__":
    app.run(
        debug=True,
        port=5000,
        use_reloader=False,
    )