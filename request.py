from openai import OpenAI
import sys
import time
from dotenv import load_dotenv
import os

load_dotenv()

def generate_video(prompt):
    client = OpenAI(
        api_key=os.getenv("API_KEY"),
        base_url="https://api.proxyapi.ru/openai/v1",
    )

    video = client.videos.create(
        model="sora-2",
        prompt=prompt,
        seconds="4",
        extra_headers={
            "Content-Type": "application/json"
        },
    )

    print("Генерация видео началась:", video)

    bar_length = 30

    while video.status in ("in_progress", "queued"):
        time.sleep(5)

        video = client.videos.retrieve(video.id)
        progress = getattr(video, "progress", 0) or 0

        filled_length = int((progress / 100) * bar_length)
        bar = "=" * filled_length + "-" * (bar_length - filled_length)
        status_text = "В очереди" if video.status == "queued" else "Обработка"

        sys.stdout.write(f"\r{status_text}: [{bar}] {progress:.1f}%")
        sys.stdout.flush()

    sys.stdout.write("\n")

    if video.status == "failed":
        message = getattr(
            getattr(video, "error", None),
            "message",
            "Генерация видео не удалась"
        )
        print(message)
        return

    print("Генерация видео завершена:", video)
    print("Скачивание видео...")

    content = client.videos.download_content(video.id, variant="video")
    content.write_to_file("video.mp4")

    print("Файл video.mp4 сохранён")


if __name__ == "__main__":
    generate_video(
        "Космонавт сидит на красной планете на берегу зеленого океана с волнами и читает газету PRAVDA."
    )
