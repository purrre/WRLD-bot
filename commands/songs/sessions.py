import os
import re
import urllib.parse

import discord
from discord.ext import bridge, commands

from config import NOT_YOURS, emojis, endpoints
from utils.functions import downloadUrl, checkApiHealth, apiHost
from utils.database import db
from utils.components import createContainer, createView, createSongDropdown
from utils.songs import (
    song_title, build_session_asset_view, build_not_found_view, find_best_session_asset,
    SessionEditSendButton, SessionZipSendButton,
)

class SessionsCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def health_check(self, ctx):
        if not await checkApiHealth(endpoints.jwa):
            await ctx.respond(
                f"{emojis.fail} {apiHost(endpoints.jwa)} is down. Please try again later.\n-# If this persists, contact `@purree`",
                ephemeral=True,
            )
            return False
        return True

    @staticmethod
    def get_all_titles(matched_song):
        if not matched_song:
            return None
        main, alts = song_title(matched_song)
        return ([main] + alts if main else alts) or None

    @staticmethod
    async def _assets_for_song(song):
        zip_paths, _, _ = await find_best_session_asset("", kind="zip", song=song)
        edit_paths, _, _ = await find_best_session_asset("", kind="edit", song=song)
        return zip_paths, edit_paths

    def _session_message_view(self, matched_song, zip_paths, edit_paths, asset_songs=None, user_id=None):
        zip_path = zip_paths[0] if zip_paths else None
        edit_path = edit_paths[0] if edit_paths else None
        buttons = []
        if zip_path:
            buttons.append(discord.ui.Button(label="📁 Session Zip", style=discord.ButtonStyle.link, url=downloadUrl(zip_path, plus=True)))
        if edit_path:
            buttons.append(SessionEditSendButton(edit_path))
            buttons.append(discord.ui.Button(label="\u200b", style=discord.ButtonStyle.link, url=downloadUrl(edit_path)))
        view = build_session_asset_view(
            title=matched_song.get("name") if matched_song else "Session",
            all_titles=self.get_all_titles(matched_song),
            category="Session",
            path=zip_path or edit_path,
            song=matched_song,
            button=buttons[0],
            extra_buttons=buttons[1:] if len(buttons) > 1 else None,
            show_file=False,
        )
        if asset_songs and len(asset_songs) > 1:
            async def on_song_select(interaction, song_id):
                if interaction.user.id != user_id:
                    return await interaction.response.send_message(NOT_YOURS, ephemeral=True)
                await interaction.response.defer()
                selected = next((s for s in asset_songs if str(s.get("public_id")) == str(song_id)), None)
                if selected:
                    z, e = await self._assets_for_song(selected)
                    new_view = self._session_message_view(selected, z, e, asset_songs, user_id)
                    view.stop()
                    await interaction.edit_original_response(view=new_view)
            dropdown = createSongDropdown(asset_songs, user_id, "Choose a song...", on_song_select)
            view.add_item(discord.ui.ActionRow(dropdown))
        return view

    @bridge.bridge_command(aliases=["sessions", "rs", "studiosession"], description="Get the recording session for a track")
    @bridge.bridge_option(name="song", description="Name of the song to search for", required=True)
    @commands.cooldown(1, 15, commands.BucketType.user)
    async def session(self, ctx, *, song: str):
        await ctx.defer()
        if not await self.health_check(ctx):
            return
        zip_paths, matched_song, zip_others = await find_best_session_asset(song, kind="zip")
        if matched_song:
            edit_paths, _, _ = await find_best_session_asset(song, kind="edit", song=matched_song)
            asset_songs = [matched_song, *zip_others]
        else:
            edit_paths, matched_song, edit_others = await find_best_session_asset(song, kind="edit")
            asset_songs = ([matched_song] if matched_song else []) + edit_others
            if matched_song:
                zip_paths, _, _ = await find_best_session_asset(song, kind="zip", song=matched_song)
        if not zip_paths and not edit_paths:
            return await ctx.respond(f"{emojis.fail} No session found for **{song}**.", ephemeral=True)
        await db.incrementStat("session_zips_found")
        view = self._session_message_view(matched_song, zip_paths, edit_paths, asset_songs, ctx.author.id)
        await ctx.respond(view=view)

    @bridge.bridge_command(aliases=["sz"], description="Get a recording session zip for a track")
    @bridge.bridge_option(name="song", description="Name of the song to search for", required=True)
    @commands.cooldown(1, 15, commands.BucketType.user)
    async def sessionzip(self, ctx, *, song: str):
        await ctx.defer()
        if not await self.health_check(ctx):
            return
        paths, matched_song, _ = await find_best_session_asset(song, kind="zip")
        if not paths:
            return await ctx.respond(f"{emojis.fail} No session zip found for **{song}**.", ephemeral=True)
        await db.incrementStat("session_zips_found")
        if len(paths) == 1:
            return await self._respond_session_zip(ctx, paths[0], matched_song)
        await self._respond_session_zip_disambiguation(ctx, song, paths, matched_song)

    @staticmethod
    def _session_zip_view(path, matched_song, all_titles):
        file_title = re.sub(r"\s*\(protools\)\s*$", "", os.path.splitext(os.path.basename(path))[0], flags=re.IGNORECASE).strip()
        return build_session_asset_view(
            title=file_title,
            all_titles=all_titles,
            category="Session Zip",
            path=path,
            song=matched_song,
            button=discord.ui.Button(label="📁 Session Zip", style=discord.ButtonStyle.link, url=downloadUrl(path, plus=True)),
            show_file=False,
        )

    async def _respond_session_zip(self, ctx, path, matched_song):
        view = self._session_zip_view(path, matched_song, self.get_all_titles(matched_song))
        await ctx.respond(view=view)

    async def _respond_session_zip_disambiguation(self, ctx, song, paths, matched_song):
        all_titles = self.get_all_titles(matched_song)
        pseudo_songs = []
        for i, path in enumerate(paths):
            name = re.sub(r"\s*\(protools\)\s*$", "", os.path.splitext(os.path.basename(path))[0], flags=re.IGNORECASE).strip()
            pseudo_songs.append({"public_id": str(i), "name": name, "track_titles": [name], "category": "Session Zip"})

        async def select_callback(interaction, pseudo):
            idx = int(pseudo["public_id"])
            view = self._session_zip_view(paths[idx], matched_song, all_titles)
            await interaction.edit_original_response(view=view)

        view = build_not_found_view(song, pseudo_songs, ctx.author.id, select_callback)
        await ctx.respond(view=view)

    @bridge.bridge_command(aliases=["se"], description="Get a session edit file for a track")
    @bridge.bridge_option(name="song", description="Name of the song to search for", required=True)
    @commands.cooldown(1, 15, commands.BucketType.user)
    async def sessionedit(self, ctx, *, song: str):
        await ctx.defer()
        if not await self.health_check(ctx):
            return
        paths, matched_song, _ = await find_best_session_asset(song, kind="edit")
        if not paths:
            return await ctx.respond(f"{emojis.fail} No session edit found for **{song}**.", ephemeral=True)
        await db.incrementStat("session_edits_found")
        if len(paths) == 1:
            return await self._respond_session_edit(ctx, paths[0], matched_song)
        await self._respond_session_edit_disambiguation(ctx, song, paths, matched_song)

    @staticmethod
    def _session_edit_view(path, matched_song, all_titles):
        file_title = os.path.splitext(os.path.basename(path))[0]
        return build_session_asset_view(
            title=file_title,
            all_titles=all_titles,
            category="Session Edit",
            path=path,
            song=matched_song,
            button=SessionEditSendButton(path),
            extra_buttons=[discord.ui.Button(label="\u200b", style=discord.ButtonStyle.link, url=downloadUrl(path))],
            show_file=False,
            cover_url=endpoints.cover_art + urllib.parse.quote(str(path)),
        )

    async def _respond_session_edit(self, ctx, path, matched_song):
        view = self._session_edit_view(path, matched_song, self.get_all_titles(matched_song))
        await ctx.respond(view=view)

    async def _respond_session_edit_disambiguation(self, ctx, song, paths, matched_song):
        all_titles = self.get_all_titles(matched_song)
        pseudo_songs = []
        for i, path in enumerate(paths):
            name = os.path.splitext(os.path.basename(path))[0]
            name = re.sub(r"\s*\[Session Edit\]\s*", "", name, flags=re.IGNORECASE).strip()
            pseudo_songs.append({"public_id": str(i), "name": name, "track_titles": [name], "category": "Session Edit"})

        async def select_callback(interaction, pseudo):
            idx = int(pseudo["public_id"])
            view = self._session_edit_view(paths[idx], matched_song, all_titles)
            await interaction.edit_original_response(view=view)

        view = build_not_found_view(song, pseudo_songs, ctx.author.id, select_callback)
        await ctx.respond(view=view)

def setup(bot):
    bot.add_cog(SessionsCog(bot))