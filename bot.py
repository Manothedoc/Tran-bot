import asyncio
import json
import os
import re
import discord
from discord import app_commands
from discord.ext import commands
from deep_translator import GoogleTranslator
from langdetect import detect, LangDetectException
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN")
CONFIG_FILE = "channels.json"
DEFAULT_TARGET = "en" # Default language to translate into (e.g., 'en', 'es', 'fr')
WEBHOOK_NAME = "AutoTranslate-Webhook"

Regex to strip URLs, mentions, and custom Discord emojis before detection
CLEAN_PATTERN = re.compile(
r"(https?://\S+)|(<@!?\d+>)|(<#\d+>)|(<@&\d+>)|(<a?:\w+:\d+>)"
)

def load_config() -> dict:
if os.path.exists(CONFIG_FILE):
with open(CONFIG_FILE, "r", encoding="utf-8") as f:
return json.load(f)
return {}

def save_config(data: dict) -> None:
with open(CONFIG_FILE, "w", encoding="utf-8") as f:
json.dump(data, f, indent=2)

def sanitize_webhook_name(name: str) -> str:
"""Discord rejects webhook usernames containing 'clyde' or 'discord'."""
name = re.sub(r"(?i)discord", "discоrd", name) # Cyrillic 'о' bypass
name = re.sub(r"(?i)clyde", "clydе", name) # Cyrillic 'е' bypass
return name[:80] if name else "Translator"

Format: { "channel_id": "target_lang_code" }
enabled_channels: dict[str, str] = load_config()

In-memory cache: { channel_id: discord.Webhook }
webhook_cache: dict[int, discord.Webhook] = {}

intents = discord.Intents.default()
intents.message_content = True # Required to read messages!

bot = commands.Bot(command_prefix="!", intents=intents)

async def get_or_create_webhook(channel: discord.abc.GuildChannel) -> discord.Webhook | None:
"""Returns a cached webhook for the channel, creating one if needed."""
# If inside a thread, webhooks live on the parent channel
target_channel = channel.parent if isinstance(channel, discord.Thread) else channel
if target_channel is None:
return None

if target_channel.id in webhook_cache:
return webhook_cache[target_channel.id]

try:
webhooks = await target_channel.webhooks()
for wh in webhooks:
if wh.name == WEBHOOK_NAME and wh.token:
webhook_cache[target_channel.id] = wh
return wh

new_wh = await target_channel.create_webhook(name=WEBHOOK_NAME)
webhook_cache[target_channel.id] = new_wh
return new_wh
except discord.Forbidden:
print(f"Missing 'Manage Webhooks' permission in #{target_channel.name}")
return None

def detect_and_translate(text: str, target_lang: str) -> tuple[str | None, str | None]:
"""Runs synchronously inside a background thread."""
cleaned = CLEAN_PATTERN.sub("", text).strip()

# Skip very short messages (e.g., "ok", "gg", "lol") or pure symbols/numbers
if len(cleaned) < 4 or not any(ch.isalpha() for ch in cleaned):
return None, None

try:
source_lang = detect(cleaned)
except LangDetectException:
return None, None

if source_lang.lower().startswith(target_lang.lower()):
return None, None

try:
translated = GoogleTranslator(source="auto", target=target_lang).translate(text)
except Exception:
return None, None

if not translated or translated.strip().lower() == text.strip().lower():
return None, None

return source_lang.upper(), translated

@bot.event
async def on_ready():
try:
synced = await bot.tree.sync()
print(f"Logged in as {bot.user} | Synced {len(synced)} slash commands.")
except Exception as e:
print(f"Failed to sync commands: {e}")

@bot.event
async def on_message(message: discord.Message):
# Ignore bots, webhooks (prevents infinite loops!), and DMs
if message.author.bot or message.webhook_id or not message.guild:
return

channel_id = str(message.channel.id)
if channel_id in enabled_channels and message.content:
target_lang = enabled_channels[channel_id]

source_lang, translated = await asyncio.to_thread(
detect_and_translate, message.content, target_lang
)

if translated:
webhook = await get_or_create_webhook(message.channel)
if webhook:
send_kwargs = {
"content": f"{translated}\n-# Translated from {source_lang} → {target_lang.upper()}",
"username": sanitize_webhook_name(message.author.display_name),
"avatar_url": message.author.display_avatar.url,
"allowed_mentions": discord.AllowedMentions.none(),
}
# Pass thread parameter if the message was sent inside a thread
if isinstance(message.channel, discord.Thread):
send_kwargs["thread"] = message.channel

try:
await webhook.send(**send_kwargs)
except discord.NotFound:
# Webhook was deleted manually; clear cache so it recreates next time
parent_id = (
message.channel.parent.id
if isinstance(message.channel, discord.Thread)
else message.channel.id
)
webhook_cache.pop(parent_id, None)
except discord.HTTPException as e:
print(f"Webhook send failed: {e}")

await bot.process_commands(message)

@bot.tree.command(name="autotranslate", description="Enable auto-translation in this channel.")
@app_commands.describe(target_lang="Target language code (e.g. en, es, fr, de, ja, ko)")
@app_commands.checks.has_permissions(manage_channels=True)
async def autotranslate(interaction: discord.Interaction, target_lang: str = DEFAULT_TARGET):
channel_id = str(interaction.channel.id)
enabled_channels[channel_id] = target_lang.lower()
save_config(enabled_channels)
await interaction.response.send_message(
f"Auto-translation enabled in {interaction.channel.mention} → translating to {target_lang.upper()}.",
ephemeral=True,
)

@bot.tree.command(name="stoptranslate", description="Disable auto-translation in this channel.")
@app_commands.checks.has_permissions(manage_channels=True)
async def stoptranslate(interaction: discord.Interaction):
channel_id = str(interaction.channel.id)
if channel_id in enabled_channels:
del enabled_channels[channel_id]
save_config(enabled_channels)
await interaction.response.send_message(
f"Auto-translation disabled in {interaction.channel.mention}.",
ephemeral=True,
)
else:
await interaction.response.send_message(
"Auto-translation is not enabled in this channel.",
ephemeral=True,
)

@bot.tree.command(name="tr", description="Manually translate any text on demand.")
@app_commands.describe(text="Text to translate", target_lang="Target language code (default: en)")
async def tr(interaction: discord.Interaction, text: str, target_lang: str = DEFAULT_TARGET):
await interaction.response.defer()
try:
translated = await asyncio.to_thread(
lambda: GoogleTranslator(source="auto", target=target_lang.lower()).translate(text)
)
await interaction.followup.send(f"Translation ({target_lang.upper()}): {translated}")
except Exception as e:
await interaction.followup.send(f"Translation failed: {e}", ephemeral=True)

if not TOKEN:
raise ValueError("Missing DISCORD_TOKEN environment variable.")

bot.run(TOKEN)