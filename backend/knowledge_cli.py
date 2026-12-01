import argparse
import asyncio
import json

from arq import create_pool

from . import knowledge, runs
from .database import create_engine


async def execute(args):
    engine = create_engine()
    redis = None
    try:
        if args.command == "add":
            redis = await create_pool(
                runs.redis_settings(),
                job_serializer=runs.serialize_job,
                job_deserializer=json.loads,
            )
            result = await knowledge.add_source(engine, redis, args.user, args.url)
            print(json.dumps(result, default=str, ensure_ascii=False))
        else:
            result = await knowledge.list_sources(engine)
            print(json.dumps(result, default=str, ensure_ascii=False))
    finally:
        if redis is not None:
            await redis.aclose()
        await engine.dispose()


def main():
    parser = argparse.ArgumentParser(prog="python -m backend.knowledge_cli")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add")
    add.add_argument("url")
    add.add_argument("--user", default="admin")
    commands.add_parser("list")
    asyncio.run(execute(parser.parse_args()))


if __name__ == "__main__":
    main()
