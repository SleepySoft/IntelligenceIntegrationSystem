"""RSS 阅读链接和旧版全文中的分享工具、作者卡与版权页脚。"""
import re


def clean(text: str) -> str:
    text = re.sub(r"\n+Seguir leyendo\s*\Z", "", text)
    start = re.search(r"(?m)^\[Compartir en\s+Whatsapp\]\(https://web\.whatsapp\.com/", text)
    if start:
        end = text.find('"Copiar enlace")', start.end())
        if (end >= 0 and end - start.start() < 6500
                and "Desplegar Redes Sociales" in text[start.start():end]
                and "[Copiar enlace](https://" in text[start.start():end]):
            text = text[:start.start()] + text[end + len('"Copiar enlace")'):].lstrip()
    tags = text.rfind("\n## Archivado En\n")
    if tags > 0 and "#?rel=arch" in text[tags:] and "sindicacion_ep_pie_articulos" in text[tags:]:
        author = text.rfind("\n## Sobre la firma\n", 0, tags)
        if author > 0 and "Ver biografía" in text[author:tags]:
            tags = author
        text = text[:tags].rstrip()
    return text
