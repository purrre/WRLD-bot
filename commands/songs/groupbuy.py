import datetime
import re

import discord
from rapidfuzz import fuzz
from discord.ext import bridge, commands
from discord import SeparatorSpacingSize
from discord.ui import ActionRow, Select, Thumbnail, Section, TextDisplay

from config import emojis, endpoints, settings
from utils.cache import cache_manager, cache
from utils.components import createContainer, createView, getEraEmoji, buildCommandGuide
from utils.functions import normalizeMatchingText as normalizeText, extractTokens, getEraMap, getCommandInfo
from utils.songs import image_url

PROJECT_MAP = getEraMap()

def map_project_name(project):
    raw = str(project or "").strip()
    if not raw:
        return "N/A"
    if raw in PROJECT_MAP:
        return PROJECT_MAP[raw]
    raw_upper = raw.upper()
    for key, value in PROJECT_MAP.items():
        key_upper = str(key).upper()
        if raw_upper == key_upper or raw_upper.startswith(f"{key_upper} "):
            return value
    return raw

def format_price(price):
    if isinstance(price, (int, float)):
        return f"${price:,}"
    try:
        return f"${int(price):,}"
    except (TypeError, ValueError):
        return str(price).strip() or "N/A"

def format_date(value):
    raw = str(value or "").strip()
    if not raw:
        return ""
    raw = raw.splitlines()[-1].strip().rstrip(".")
    try:
        d = datetime.date.fromisoformat(raw)
        return f"{d.strftime('%B')} {d.day}, {d.year}"
    except ValueError:
        return raw

def sort_entries(entries, sort_by):
    key_map = {
        "expensive": (lambda e: e.get("price") or 0, True),
        "cheapest": (lambda e: e.get("price") or 0, False),
        "newest": (lambda e: str(e.get("start_date") or ""), True),
        "oldest": (lambda e: str(e.get("start_date") or "9999"), False),
        "host": (lambda e: str(e.get("host") or "~").lower(), False),
        "raised": (lambda e: e.get("raised") or 0, True),
        "blind": (lambda e: e.get("blind", False), True),
        "finished": (lambda e: e.get("finished", False), True),
    }
    spec = key_map.get(sort_by)
    if not spec:
        return entries
    key, reverse = spec
    return sorted(entries, key=key, reverse=reverse)

def search_entries(query, entries):
    q_norm = normalizeText(query)
    q_tokens = extractTokens(query)
    scored = []
    for entry in entries:
        aliases = [entry.get("title"), *(entry.get("alternates") or []), *(entry.get("family") or [])]
        best = 0
        seen = set()
        for alias in aliases:
            text = str(alias or "").strip()
            norm = normalizeText(text)
            if not text or not norm or norm in seen:
                continue
            seen.add(norm)
            a_tokens = extractTokens(alias)
            score = fuzz.WRatio(q_norm, norm)
            if norm == q_norm:
                score += 140
            elif q_norm and q_norm in norm:
                score += 60
            if q_tokens and all(t in a_tokens for t in q_tokens):
                score += 50
                if a_tokens[:len(q_tokens)] == q_tokens:
                    score += 25
            best = max(best, int(score))
        if best >= 75:
            scored.append((best, entry))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [e for _, e in scored]

def get_year_container(year_data):
    total = year_data.get("total", 0)
    return createContainer(
        title=f"{emojis.crown} {year_data['year']} Groupbuy Summary",
        description=f"-# {year_data.get('label', 'Groupbuys / Personal Buys')}",
        fields=[
            ("Money Spent", format_price(total)),
            ("Finished", year_data.get("finished", "N/A")),
            ("Surfaced as OG", year_data.get("surfaced", "N/A")),
        ],
        heading="##",
    )

def _emoji_to_url(emoji_str):
    if not emoji_str:
        return None
    match = re.search(r"<(a?):(\w+):(\d+)>", str(emoji_str))
    if not match:
        return None
    ext = "gif" if match.group(1) else "png"
    return f"https://cdn.discordapp.com/emojis/{match.group(3)}.{ext}"

def find_groupbuy_entry(song):
    pid = song.get("public_id")
    name = str(song.get("name") or "").strip().lower()
    titles = {str(t).strip().lower() for t in (song.get("track_titles") or [])}
    titles.discard("")
    for entry in cache.getGroupbuyEntries():
        if pid is not None and pid in (entry.get("song_ids") or []):
            return entry
        names = {str(entry.get("title", "")).strip().lower()}
        names |= {str(n).strip().lower() for n in (entry.get("song_names") or [])}
        names.discard("")
        if (name and name in names) or (titles & names):
            return entry
    return None

async def create_groupbuy_container(entry):
    title = entry.get("title", "Unknown")
    alts = [str(a).strip() for a in (entry.get("alternates") or []) if str(a).strip() and str(a).strip() != title]
    icon = lambda v: emojis.thumbsup if v is True else emojis.thumbsdown
    price = entry.get("price", 0)
    raised = entry.get("raised", 0)
    era_name = entry.get("project", "")
    era_emoji = getEraEmoji({"era": era_name}) if era_name else None
    header_lines = [f"### {title}"]
    if price:
        header_lines.append(f"-# Price: **{format_price(price)}**")
    if alts:
        header_lines.append(f"-# Songs: {', '.join(alts[:6])}")
    cont = createContainer()
    img = image_url(entry) or _emoji_to_url(era_emoji)
    if img:
        cont.add_item(Section(TextDisplay("\n".join(header_lines)), accessory=Thumbnail(img)))
    else:
        cont.add_text("\n".join(header_lines))
    cont.add_separator(divider=True, spacing=SeparatorSpacingSize.small)
    era_disp = map_project_name(era_name) if era_name else "N/A"
    cont.add_text(f"**Era**\n{era_disp}")
    if raised:
        cont.add_text(f"**Raised**\n{format_price(raised)}")
    start = format_date(entry.get("start_date"))
    end = format_date(entry.get("end_date"))
    if start:
        cont.add_text(f"**Start Date**\n{start}")
    if end:
        cont.add_text(f"**End Date**\n{end}")
    info_lines = [
        f"Finished: {icon(entry.get('finished', False))}",
        f"OG Surfaced: {icon(entry.get('ogfile', False))}",
        f"Blind: {icon(entry.get('blind', False))}",
    ]
    host = str(entry.get("host", "")).strip()
    if host and host.lower() not in {"n/a", "-", "unknown"}:
        info_lines.append(f"Host: **{host}**")
    cont.add_text("**Info**\n" + "\n".join(info_lines))
    notes = str(entry.get("notes", "")).strip()
    if notes and notes.lower() not in {"-", "n/a", "none"}:
        cont.add_text(f"**Notes**\n{notes}")
    return cont

class GroupbuysCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    def build_dropdown(self, matches, year_option=None):
        items = []
        seen = set()
        if year_option:
            items.append({
                "title": f"⭐ {year_option['year']} Summary",
                "name": f"⭐ {year_option['year']} Summary",
                "public_id": f"YEAR_{year_option['year']}",
                "alternates": [],
                "project": year_option.get("label", "Statistics"),
            })
        for match in matches:
            title = match.get("title")
            if not title or title in seen:
                continue
            era = match.get("project", "")
            era_emoji = getEraEmoji({"era": era}) if era else None
            items.append({**match, "name": title, "public_id": title, "era_emoji": era_emoji})
            seen.add(title)
            if len(items) >= 25:
                break
        return items

    def attach_dropdown(self, cont, matches, user_id, callback, year_option=None):
        items = self.build_dropdown(matches, year_option)
        if not items:
            return
        options = []
        for item in items:
            label = str(item.get("title", item.get("name", "")))[:100]
            alts = [str(a).strip() for a in (item.get("alternates") or []) if str(a).strip() and str(a).strip() != label]
            desc = ", ".join(alts[:3]) or None
            if desc and len(desc) > 100:
                desc = desc[:97] + "..."
            options.append(discord.SelectOption(label=label, description=desc, value=str(item["public_id"]), emoji=item.get("era_emoji")))
        dropdown = Select(placeholder="Choose a groupbuy...", options=options)
        async def on_select(interaction):
            if interaction.user.id != user_id:
                return await interaction.response.send_message("not yours", ephemeral=True)
            await callback(interaction, dropdown.values[0])
        dropdown.callback = on_select
        cont.add_item(ActionRow(dropdown))

    def build_groupbuy_view(self, content, matches, user_id, year_option=None):
        async def on_select(interaction, selected_id):
            if str(selected_id).startswith("YEAR_"):
                year = str(selected_id).split("YEAR_", 1)[1]
                year_data = (cache.getGroupbuyYearlyStats() or {}).get(year)
                if not year_data:
                    return await interaction.response.send_message(f"{emojis.fail} No yearly data found.", ephemeral=True)
                next_cont = get_year_container(year_data)
                self.attach_dropdown(next_cont, matches, user_id, on_select, year_option)
                return await interaction.response.edit_message(view=createView(next_cont))
            selected = next((item for item in matches if str(item.get("title")) == str(selected_id)), None)
            if not selected:
                return await interaction.response.send_message(f"{emojis.fail} No groupbuy found.", ephemeral=True)
            next_cont = await create_groupbuy_container(selected)
            self.attach_dropdown(next_cont, matches, user_id, on_select, year_option)
            await interaction.response.edit_message(view=createView(next_cont))
        self.attach_dropdown(content, matches, user_id, on_select, year_option)
        return createView(content)

    def build_sort_dropdown(self, user_id, callback):
        options = [
            discord.SelectOption(label="Most Expensive", value="expensive", emoji="💰"),
            discord.SelectOption(label="Cheapest", value="cheapest", emoji="🏷️"),
            discord.SelectOption(label="Newest", value="newest", emoji="🆕"),
            discord.SelectOption(label="Oldest", value="oldest", emoji="📅"),
            discord.SelectOption(label="By Host", value="host", emoji="👤"),
            discord.SelectOption(label="Most Raised", value="raised", emoji="📈"),
            discord.SelectOption(label="Blind", value="blind", emoji="🙈"),
            discord.SelectOption(label="Finished", value="finished", emoji="✅"),
        ]
        dropdown = Select(placeholder="Sort groupbuys by...", options=options)
        async def on_select(interaction):
            if interaction.user.id != user_id:
                return await interaction.response.send_message("not yours", ephemeral=True)
            await callback(interaction, dropdown.values[0])
        dropdown.callback = on_select
        return dropdown

    @bridge.bridge_command(aliases=["gb"], description="Show groupbuy information")
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def groupbuy(self, ctx, *, query: str = None):
        await ctx.defer()
        data = cache.getGroupbuys()
        if not data:
            await cache_manager.syncEndpoint("groupbuys", endpoints.groupbuys)
            data = cache.getGroupbuys()
        if not data:
            return await ctx.respond(f"{emojis.fail} Failed to load groupbuy data.")
        yearly_stats = data.get("yearly_stats", {}) if isinstance(data, dict) else {}
        entries = data.get("entries", []) if isinstance(data, dict) else []
        if not query:
            info = getCommandInfo().get("groupbuy")
            prefix = getattr(ctx, "clean_prefix", None) or getattr(ctx, "prefix", None) or settings.prefix
            aliases = getattr(ctx.command, "aliases", None) or []
            if info:
                return await ctx.respond(view=buildCommandGuide(info, prefix, aliases))
            cont = createContainer(title="Groupbuy Browser", heading="##", description="Search for a groupbuy with `,gb <name>`.")
            return await ctx.respond(view=createView(cont))
        year_option = yearly_stats.get(str(query).strip())
        matches = search_entries(query, entries)
        if year_option and not matches:
            return await ctx.respond(view=createView(get_year_container(year_option)))
        if not matches:
            return await ctx.respond(f"{emojis.fail} No groupbuy information found for `{query}`.")
        cont = get_year_container(year_option) if year_option else await create_groupbuy_container(matches[0])
        view = self.build_groupbuy_view(cont, matches, ctx.author.id, year_option)
        await ctx.respond(view=view)

def setup(bot):
    bot.add_cog(GroupbuysCog(bot))
