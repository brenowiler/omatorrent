import asyncio
import sys

USAGE = """uso: python -m omatorrent            inicia o servidor
     python -m omatorrent testar [palavra]  confere se cada fonte responde
     python -m omatorrent exportar          grava as fontes em fontes.json, sem chaves"""


async def test(query):
    import aiohttp

    from .config import Config
    from .sources import Sources
    cfg = Config()
    async with aiohttp.ClientSession(trust_env=True, headers={"User-Agent": "omatorrent"},
                                     timeout=aiohttp.ClientTimeout(total=25)) as http:
        sources = Sources(cfg, http)
        results = await asyncio.gather(*(sources.test(k, query) for k, _ in sources.testable()))
    for (_, name), r in zip(sources.testable(), results):
        mark = "ok   " if r["ok"] and r["count"] else "vazia" if r["ok"] else "ERRO "
        print(f"{mark}  {r['ms'] / 1000:5.1f}s  {name[:60]:60}  {r['error'] or r['note']}")
    return 1 if any(not r["ok"] for r in results) else 0


def export():
    from .config import SOURCES, Config
    from .share import dump, export
    data, skipped = export(Config())
    SOURCES.write_text(dump(data), encoding="utf-8")
    print(f"Fontes gravadas em {SOURCES}. Confira o arquivo antes de publicar.")
    for x in skipped:
        print(f"  ficou de fora, o endereço parece ter uma credencial: {x}")


args = sys.argv[1:]
if not args:
    from .server import main
    main()
elif args[0] == "testar":
    sys.exit(asyncio.run(test(" ".join(args[1:]) or "brasil")))
elif args == ["exportar"]:
    export()
else:
    sys.exit(USAGE)
