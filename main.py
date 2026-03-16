import discord
from discord.ext import commands, tasks
from discord import app_commands
import sqlite3
import asyncio
from datetime import datetime, timedelta
import os
from typing import Optional, List, Dict, Any
import logging
import re
import random
import string

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('ticket_bot.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# Configuration - REPLACE THESE WITH YOUR ACTUAL IDs
TICKET_COLOR = 0x7208f5
SUPPORT_ROLE_ID = 123456789012345678  # Replace with your support role ID
ADMIN_ROLE_ID = 123456789012345679    # Replace with your admin role ID
STAFF_CHANNEL_ID = 123456789012345680 # Replace with your staff channel ID
VOICE_CHANNEL_ID = 123456789012345681 # Replace with your voice channel ID

# Database setup
class Database:
    def __init__(self, db_path="tickets.db"):
        self.db_path = db_path
        self.init_db()
    
    def init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            
            # Tickets table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS tickets (
                    ticket_id TEXT PRIMARY KEY,
                    channel_id INTEGER UNIQUE,
                    opener_id INTEGER,
                    opener_name TEXT,
                    ticket_type TEXT,
                    reason TEXT,
                    open_time TIMESTAMP,
                    close_time TIMESTAMP,
                    claimed_by_id INTEGER,
                    claimed_by_name TEXT,
                    duration TEXT,
                    status TEXT DEFAULT 'open'
                )
            ''')
            
            # Feedback table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS feedback (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticket_id TEXT,
                    user_id INTEGER,
                    user_name TEXT,
                    staff_id INTEGER,
                    staff_name TEXT,
                    rating INTEGER,
                    feedback_time TIMESTAMP,
                    FOREIGN KEY (ticket_id) REFERENCES tickets (ticket_id)
                )
            ''')
            
            # Config table for bot settings
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS config (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            ''')
            
            conn.commit()
    
    def create_ticket(self, ticket_id, channel_id, opener_id, opener_name, ticket_type, reason):
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO tickets (ticket_id, channel_id, opener_id, opener_name, ticket_type, reason, open_time, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ''', (ticket_id, channel_id, opener_id, opener_name, ticket_type, reason, datetime.now().isoformat(), 'open'))
            conn.commit()
            return cursor.lastrowid
    
    def get_ticket(self, channel_id):
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT * FROM tickets WHERE channel_id = ?', (channel_id,))
            row = cursor.fetchone()
            if row:
                return {
                    'ticket_id': row[0],
                    'channel_id': row[1],
                    'opener_id': row[2],
                    'opener_name': row[3],
                    'ticket_type': row[4],
                    'reason': row[5],
                    'open_time': row[6],
                    'close_time': row[7],
                    'claimed_by_id': row[8],
                    'claimed_by_name': row[9],
                    'duration': row[10],
                    'status': row[11]
                }
            return None
    
    def update_ticket_claim(self, channel_id, claimed_by_id, claimed_by_name):
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute('''
                UPDATE tickets 
                SET claimed_by_id = ?, claimed_by_name = ?
                WHERE channel_id = ?
            ''', (claimed_by_id, claimed_by_name, channel_id))
            conn.commit()
    
    def close_ticket(self, channel_id):
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            close_time = datetime.now().isoformat()
            
            cursor.execute('SELECT open_time FROM tickets WHERE channel_id = ?', (channel_id,))
            result = cursor.fetchone()
            if result:
                open_time = datetime.fromisoformat(result[0])
                duration = str(datetime.now() - open_time)
                
                cursor.execute('''
                    UPDATE tickets 
                    SET close_time = ?, duration = ?, status = 'closed'
                    WHERE channel_id = ?
                ''', (close_time, duration, channel_id))
                conn.commit()
    
    def save_feedback(self, ticket_id, user_id, user_name, staff_id, staff_name, rating):
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO feedback (ticket_id, user_id, user_name, staff_id, staff_name, rating, feedback_time)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (ticket_id, user_id, user_name, staff_id, staff_name, rating, datetime.now().isoformat()))
            conn.commit()
    
    def get_config(self, key):
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT value FROM config WHERE key = ?', (key,))
            result = cursor.fetchone()
            return result[0] if result else None
    
    def set_config(self, key, value):
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT OR REPLACE INTO config (key, value)
                VALUES (?, ?)
            ''', (key, value))
            conn.commit()
    
    def get_ticket_stats(self):
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            stats = {}
            
            cursor.execute('SELECT COUNT(*) FROM tickets WHERE status = "open"')
            stats['open_tickets'] = cursor.fetchone()[0]
            
            cursor.execute('SELECT COUNT(*) FROM tickets WHERE status = "closed"')
            stats['closed_tickets'] = cursor.fetchone()[0]
            
            cursor.execute('SELECT AVG(rating) FROM feedback')
            avg_rating = cursor.fetchone()[0]
            stats['avg_rating'] = round(avg_rating, 2) if avg_rating else 0
            
            return stats

# Ticket Panel View
class TicketPanelView(discord.ui.View):
    def __init__(self, bot):
        super().__init__(timeout=None)
        self.bot = bot
    
    @discord.ui.select(
        custom_id="ticket_type_select",
        placeholder="Please select a type to open a ticket",
        options=[
            discord.SelectOption(
                label="Support Ticket",
                description="Open a ticket for support",
                emoji="🎫",
                value="support"
            ),
            discord.SelectOption(
                label="Administrator Ticket",
                description="Open a ticket to speak to an administrator",
                emoji="👑",
                value="admin"
            )
        ]
    )
    async def ticket_type_callback(self, interaction: discord.Interaction, select: discord.ui.Select):
        await interaction.response.send_modal(ReasonModal(self.bot, select.values[0]))

# Reason Modal
class ReasonModal(discord.ui.Modal, title="Ticket System"):
    reason = discord.ui.TextInput(
        label="Reason *",
        placeholder="Please provide all the details of the reason for opening the ticket",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=1000
    )
    
    def __init__(self, bot, ticket_type):
        super().__init__()
        self.bot = bot
        self.ticket_type = ticket_type
    
    async def on_submit(self, interaction: discord.Interaction):
        reason = self.reason.value
        
        # Check for meaningless reasons
        if self.is_meaningless_reason(reason):
            # Apply 3-hour timeout
            try:
                timeout_duration = timedelta(hours=3)
                await interaction.user.timeout(timeout_duration, reason="Invalid ticket reason provided")
                
                embed = discord.Embed(
                    title="❌ Invalid Reason",
                    description="Your ticket reason was detected as meaningless. You have been timed out for 3 hours.\n\nPlease provide a valid reason when creating a ticket.",
                    color=TICKET_COLOR
                )
                await interaction.response.send_message(embed=embed, ephemeral=True)
                return
            except:
                embed = discord.Embed(
                    title="❌ Invalid Reason",
                    description="Your ticket reason was detected as meaningless. Please provide a valid reason.",
                    color=TICKET_COLOR
                )
                await interaction.response.send_message(embed=embed, ephemeral=True)
                return
        
        # Create ticket
        await self.create_ticket(interaction, reason)
    
    def is_meaningless_reason(self, reason):
        reason_lower = reason.lower().strip()
        
        meaningless_patterns = [
            r'^(hi|hello|hey|test|help)$',
            r'^help$',
            r'^i need help$',
            r'^accept me admin$',
            r'^.{1,3}$',  # Very short messages
            r'^(hi+|hello+|hey+|test+)$',
            r'^(help me|pls|please)$',
            r'^(admin|support|ticket)$',
            r'^(asdasd|qwerty|123|abc)$'
        ]
        
        for pattern in meaningless_patterns:
            if re.match(pattern, reason_lower):
                return True
        return False
    
    async def create_ticket(self, interaction: discord.Interaction, reason):
        # Generate ticket ID
        ticket_id = f"TICKET-{random.randint(1000, 9999)}"
        
        # Get or create ticket category
        guild = interaction.guild
        category = discord.utils.get(guild.categories, name="TICKETS")
        if not category:
            category = await guild.create_category("TICKETS")
        
        # Get roles from config
        support_role_id = self.bot.db.get_config('support_role_id')
        admin_role_id = self.bot.db.get_config('admin_role_id')
        
        support_role = guild.get_role(int(support_role_id)) if support_role_id else None
        admin_role = guild.get_role(int(admin_role_id)) if admin_role_id else None
        
        # Set permissions
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            interaction.user: discord.PermissionOverwrite(read_messages=True, send_messages=True),
            guild.me: discord.PermissionOverwrite(read_messages=True, send_messages=True)
        }
        
        if support_role:
            overwrites[support_role] = discord.PermissionOverwrite(read_messages=True, send_messages=True)
        if admin_role:
            overwrites[admin_role] = discord.PermissionOverwrite(read_messages=True, send_messages=True)
        
        # Create channel
        channel_name = f"{self.ticket_type}-{interaction.user.name}".lower()
        channel_name = re.sub(r'[^a-z0-9-]', '', channel_name)[:50]
        
        ticket_channel = await category.create_text_channel(
            name=channel_name,
            overwrites=overwrites,
            topic=f"Ticket ID: {ticket_id} | Type: {self.ticket_type} | Opened by: {interaction.user}"
        )
        
        # Save to database
        self.bot.db.create_ticket(
            ticket_id=ticket_id,
            channel_id=ticket_channel.id,
            opener_id=interaction.user.id,
            opener_name=str(interaction.user),
            ticket_type=self.ticket_type,
            reason=reason
        )
        
        # Send success message
        success_embed = discord.Embed(
            title="✅ Ticket Created",
            description="Your ticket has been created successfully.",
            color=TICKET_COLOR
        )
        success_embed.set_image(url="https://i.imgur.com/success-image.png")  # Replace with actual image
        
        view = discord.ui.View()
        view.add_item(discord.ui.Button(
            label="🔗 Go To Ticket",
            style=discord.ButtonStyle.link,
            url=f"https://discord.com/channels/{guild.id}/{ticket_channel.id}"
        ))
        
        await interaction.response.send_message(embed=success_embed, view=view, ephemeral=True)
        
        # Send messages in ticket channel
        await self.send_ticket_messages(ticket_channel, interaction.user, reason, self.ticket_type)
    
    async def send_ticket_messages(self, channel, user, reason, ticket_type):
        # Welcome embed
        welcome_embed = discord.Embed(
            title=f"🎫 Ticket Created – {ticket_type.title()} Ticket",
            description="Please wait for the staff to assist you.\n\nTo save time, please write the full reason for opening the ticket.",
            color=TICKET_COLOR
        )
        welcome_embed.set_image(url="https://i.imgur.com/waiting-image.png")  # Replace with actual image
        await channel.send(embed=welcome_embed)
        
        # Reason embed
        reason_embed = discord.Embed(
            title="📝 Ticket System – Reason",
            description=f"```\n{reason}\n```",
            color=TICKET_COLOR
        )
        await channel.send(embed=reason_embed)
        
        # Get support role
        support_role_id = self.bot.db.get_config('support_role_id')
        if support_role_id:
            support_role = channel.guild.get_role(int(support_role_id))
            if support_role:
                await channel.send(f"{support_role.mention} A new ticket has been opened!")
        
        # Send control buttons
        await channel.send(
            "**🛠️ Ticket Controls**",
            view=TicketControlView(self.bot, user.id, ticket_type)
        )

# Ticket Control View
class TicketControlView(discord.ui.View):
    def __init__(self, bot, opener_id, ticket_type):
        super().__init__(timeout=None)
        self.bot = bot
        self.opener_id = opener_id
        self.ticket_type = ticket_type
        self.claimed_by = None
    
    @discord.ui.button(label="Claim", style=discord.ButtonStyle.primary, custom_id="claim_ticket", emoji="📌")
    async def claim_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self.is_staff(interaction.user):
            await interaction.response.send_message("❌ You don't have permission to claim tickets.", ephemeral=True)
            return
        
        if self.claimed_by:
            await interaction.response.send_message(f"❌ This ticket is already claimed by {self.claimed_by.mention}", ephemeral=True)
            return
        
        self.claimed_by = interaction.user
        button.disabled = True
        
        # Update database
        self.bot.db.update_ticket_claim(interaction.channel_id, interaction.user.id, str(interaction.user))
        
        await interaction.response.edit_message(view=self)
        await interaction.followup.send(f"✅ The ticket has been claimed by {interaction.user.mention}.")
    
    @discord.ui.button(label="Unclaim", style=discord.ButtonStyle.secondary, custom_id="unclaim_ticket", emoji="↩️")
    async def unclaim_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self.is_staff(interaction.user):
            await interaction.response.send_message("❌ You don't have permission to unclaim tickets.", ephemeral=True)
            return
        
        if not self.claimed_by:
            await interaction.response.send_message("❌ This ticket is not claimed.", ephemeral=True)
            return
        
        if interaction.user != self.claimed_by and not await self.is_admin(interaction.user):
            await interaction.response.send_message("❌ Only the claimer or admins can unclaim this ticket.", ephemeral=True)
            return
        
        self.claimed_by = None
        button.disabled = False
        
        # Update database
        self.bot.db.update_ticket_claim(interaction.channel_id, None, None)
        
        await interaction.response.edit_message(view=self)
        await interaction.followup.send(f"✅ The ticket has been unclaimed by {interaction.user.mention}.")
    
    @discord.ui.button(label="Options", style=discord.ButtonStyle.secondary, custom_id="ticket_options", emoji="⚙️")
    async def options_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self.is_staff(interaction.user):
            await interaction.response.send_message("❌ You don't have permission to use this.", ephemeral=True)
            return
        
        view = TicketOptionsView(self.bot, interaction.channel)
        await interaction.response.send_message("**⚙️ Ticket Options**", view=view, ephemeral=True)
    
    @discord.ui.button(label="Close", style=discord.ButtonStyle.danger, custom_id="close_ticket", emoji="🔒")
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        # Check permission (staff or ticket opener)
        has_permission = interaction.user.id == self.opener_id or await self.is_staff(interaction.user)
        
        if not has_permission:
            await interaction.response.send_message("❌ You don't have permission to close this ticket.", ephemeral=True)
            return
        
        view = TicketCloseConfirmView(self.bot, self.opener_id, self.claimed_by, interaction.channel)
        await interaction.response.send_message("⚠️ Are you sure you want to close this ticket?", view=view, ephemeral=True)
    
    async def is_staff(self, user):
        support_role_id = self.bot.db.get_config('support_role_id')
        admin_role_id = self.bot.db.get_config('admin_role_id')
        
        if support_role_id and user.get_role(int(support_role_id)):
            return True
        if admin_role_id and user.get_role(int(admin_role_id)):
            return True
        return False
    
    async def is_admin(self, user):
        admin_role_id = self.bot.db.get_config('admin_role_id')
        return admin_role_id and user.get_role(int(admin_role_id))

# Ticket Options View
class TicketOptionsView(discord.ui.View):
    def __init__(self, bot, channel):
        super().__init__(timeout=60)
        self.bot = bot
        self.channel = channel
    
    @discord.ui.button(label="Add User", style=discord.ButtonStyle.success, emoji="➕")
    async def add_user_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(AddUserModal(self.bot, self.channel))
    
    @discord.ui.button(label="Remove User", style=discord.ButtonStyle.danger, emoji="➖")
    async def remove_user_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(RemoveUserModal(self.bot, self.channel))
    
    @discord.ui.button(label="Transcript", style=discord.ButtonStyle.secondary, emoji="📄")
    async def transcript_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        
        messages = []
        async for message in self.channel.history(limit=None, oldest_first=True):
            timestamp = message.created_at.strftime("%Y-%m-%d %H:%M:%S")
            messages.append(f"[{timestamp}] {message.author}: {message.content}")
        
        transcript = "\n".join(messages)
        filename = f"transcript-{self.channel.name}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.txt"
        
        with open(filename, "w", encoding="utf-8") as f:
            f.write(f"Ticket Transcript: {self.channel.name}\n")
            f.write(f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write("=" * 50 + "\n\n")
            f.write(transcript)
        
        await interaction.followup.send(file=discord.File(filename), ephemeral=True)
        os.remove(filename)

# Add User Modal
class AddUserModal(discord.ui.Modal, title="Add User to Ticket"):
    user_id = discord.ui.TextInput(
        label="User ID",
        placeholder="Enter the user ID to add",
        required=True
    )
    
    def __init__(self, bot, channel):
        super().__init__()
        self.bot = bot
        self.channel = channel
    
    async def on_submit(self, interaction: discord.Interaction):
        try:
            user_id = int(self.user_id.value)
            user = await interaction.guild.fetch_member(user_id)
            
            if user:
                await self.channel.set_permissions(user, read_messages=True, send_messages=True)
                await interaction.response.send_message(f"✅ Added {user.mention} to the ticket.", ephemeral=True)
            else:
                await interaction.response.send_message("❌ User not found.", ephemeral=True)
        except ValueError:
            await interaction.response.send_message("❌ Invalid user ID.", ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"❌ Error: {e}", ephemeral=True)

# Remove User Modal
class RemoveUserModal(discord.ui.Modal, title="Remove User from Ticket"):
    user_id = discord.ui.TextInput(
        label="User ID",
        placeholder="Enter the user ID to remove",
        required=True
    )
    
    def __init__(self, bot, channel):
        super().__init__()
        self.bot = bot
        self.channel = channel
    
    async def on_submit(self, interaction: discord.Interaction):
        try:
            user_id = int(self.user_id.value)
            
            if user_id == interaction.user.id:
                await interaction.response.send_message("❌ You cannot remove yourself.", ephemeral=True)
                return
            
            user = await interaction.guild.fetch_member(user_id)
            
            if user:
                await self.channel.set_permissions(user, overwrite=None)
                await interaction.response.send_message(f"✅ Removed {user.mention} from the ticket.", ephemeral=True)
            else:
                await interaction.response.send_message("❌ User not found.", ephemeral=True)
        except ValueError:
            await interaction.response.send_message("❌ Invalid user ID.", ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"❌ Error: {e}", ephemeral=True)

# Ticket Close Confirm View
class TicketCloseConfirmView(discord.ui.View):
    def __init__(self, bot, opener_id, claimed_by, channel):
        super().__init__(timeout=60)
        self.bot = bot
        self.opener_id = opener_id
        self.claimed_by = claimed_by
        self.channel = channel
    
    @discord.ui.button(label="Yes, Close Ticket", style=discord.ButtonStyle.danger)
    async def confirm_close(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.close_ticket(interaction)
    
    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel_close(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="❌ Ticket closure cancelled.", view=None)
    
    async def close_ticket(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        
        # Get ticket info
        ticket_info = self.bot.db.get_ticket(self.channel.id)
        
        if not ticket_info:
            await interaction.followup.send("❌ Ticket information not found.", ephemeral=True)
            return
        
        # Close in database
        self.bot.db.close_ticket(self.channel.id)
        
        # Send DM to ticket opener
        opener = interaction.guild.get_member(self.opener_id)
        if opener:
            await self.send_close_dm(opener, ticket_info, interaction.user)
        
        # Send feedback request
        await self.send_feedback_request(opener, ticket_info)
        
        # Log to staff channel
        await self.log_to_staff_channel(interaction.guild, ticket_info)
        
        # Send closing message
        await self.channel.send("🔒 Ticket is being closed in 5 seconds...")
        
        # Delete channel after delay
        await asyncio.sleep(5)
        await self.channel.delete()
        
        await interaction.followup.send("✅ Ticket closed successfully.", ephemeral=True)
    
    async def send_close_dm(self, user, ticket_info, closer):
        embed = discord.Embed(
            title="🔒 Your ticket has been closed.",
            color=TICKET_COLOR
        )
        
        embed.add_field(name="Opened By", value=ticket_info['opener_name'], inline=True)
        embed.add_field(name="Claimed By", value=ticket_info['claimed_by_name'] or "Not claimed", inline=True)
        embed.add_field(name="Reason", value=ticket_info['reason'][:100] + "..." if len(ticket_info['reason']) > 100 else ticket_info['reason'], inline=False)
        embed.add_field(name="Closed By", value=str(closer), inline=True)
        embed.add_field(name="Opened At", value=datetime.fromisoformat(ticket_info['open_time']).strftime("%Y-%m-%d %H:%M:%S"), inline=True)
        embed.add_field(name="Closed At", value=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), inline=True)
        embed.add_field(name="Ticket ID", value=ticket_info['ticket_id'], inline=True)
        
        embed.set_footer(text="Thank you for contacting us 💜")
        
        try:
            await user.send(embed=embed)
        except:
            pass
    
    async def send_feedback_request(self, user, ticket_info):
        embed = discord.Embed(
            title="⭐ We value your feedback",
            description="Please rate your experience with our support team.",
            color=TICKET_COLOR
        )
        
        view = FeedbackView(self.bot, ticket_info)
        
        try:
            await user.send(embed=embed, view=view)
        except:
            pass
    
    async def log_to_staff_channel(self, guild, ticket_info):
        staff_channel_id = self.bot.db.get_config('staff_channel_id')
        if not staff_channel_id:
            return
        
        staff_channel = guild.get_channel(int(staff_channel_id))
        if not staff_channel:
            return
        
        embed = discord.Embed(
            title="📊 Ticket Closed",
            color=TICKET_COLOR
        )
        
        embed.add_field(name="Ticket ID", value=ticket_info['ticket_id'], inline=True)
        embed.add_field(name="Type", value=ticket_info['ticket_type'], inline=True)
        embed.add_field(name="Opened By", value=ticket_info['opener_name'], inline=True)
        embed.add_field(name="Claimed By", value=ticket_info['claimed_by_name'] or "Not claimed", inline=True)
        
        await staff_channel.send(embed=embed)

# Feedback View
class FeedbackView(discord.ui.View):
    def __init__(self, bot, ticket_info):
        super().__init__(timeout=300)
        self.bot = bot
        self.ticket_info = ticket_info
    
    @discord.ui.button(label="⭐", style=discord.ButtonStyle.secondary)
    async def rate_1(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.submit_rating(interaction, 1)
    
    @discord.ui.button(label="⭐⭐", style=discord.ButtonStyle.secondary)
    async def rate_2(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.submit_rating(interaction, 2)
    
    @discord.ui.button(label="⭐⭐⭐", style=discord.ButtonStyle.secondary)
    async def rate_3(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.submit_rating(interaction, 3)
    
    @discord.ui.button(label="⭐⭐⭐⭐", style=discord.ButtonStyle.secondary)
    async def rate_4(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.submit_rating(interaction, 4)
    
    @discord.ui.button(label="⭐⭐⭐⭐⭐", style=discord.ButtonStyle.success)
    async def rate_5(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.submit_rating(interaction, 5)
    
    async def submit_rating(self, interaction: discord.Interaction, rating):
        # Save to database
        self.bot.db.save_feedback(
            ticket_id=self.ticket_info['ticket_id'],
            user_id=self.ticket_info['opener_id'],
            user_name=self.ticket_info['opener_name'],
            staff_id=self.ticket_info['claimed_by_id'],
            staff_name=self.ticket_info['claimed_by_name'],
            rating=rating
        )
        
        # Log to staff channel
        staff_channel_id = self.bot.db.get_config('staff_channel_id')
        if staff_channel_id:
            staff_channel = self.bot.get_channel(int(staff_channel_id))
            if staff_channel:
                embed = discord.Embed(
                    title="📝 Ticket Feedback",
                    color=TICKET_COLOR
                )
                
                embed.add_field(name="Member", value=self.ticket_info['opener_name'], inline=True)
                embed.add_field(name="Handled By", value=self.ticket_info['claimed_by_name'] or "Not claimed", inline=True)
                embed.add_field(name="Rating", value=f"{'⭐' * rating}", inline=True)
                embed.add_field(name="Ticket ID", value=self.ticket_info['ticket_id'], inline=True)
                
                await staff_channel.send(embed=embed)
        
        # Confirm to user
        embed = discord.Embed(
            title="✅ Thank You!",
            description=f"Thank you for your feedback! You rated your experience **{rating}/5** stars.",
            color=TICKET_COLOR
        )
        
        await interaction.response.edit_message(embed=embed, view=None)

# Main Bot Class
class TicketBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True
        intents.voice_states = True
        
        super().__init__(command_prefix="!", intents=intents)
        
        self.db = Database()
        self.voice_channel = None
        self.voice_client = None
        self.initialized = False
    
    async def setup_hook(self):
        # Add persistent view
        self.add_view(TicketPanelView(self))
        self.add_view(TicketControlView(self, 0, "support"))  # Dummy values for persistent view
        
        # Sync commands
        await self.tree.sync()
        
        logger.info(f"Logged in as {self.user}")
        self.initialized = True
    
    async def on_ready(self):
        logger.info(f"Bot is ready: {self.user}")
        
        if not self.initialized:
            return
        
        # Start voice connection
        await self.join_voice_channel()
        
        # Start voice reconnect task
        self.voice_reconnect.start()
    
    @tasks.loop(seconds=30)
    async def voice_reconnect(self):
        if self.voice_client and not self.voice_client.is_connected():
            await self.join_voice_channel()
    
    async def join_voice_channel(self):
        voice_channel_id = self.db.get_config('voice_channel_id')
        if not voice_channel_id:
            return
        
        try:
            channel = self.get_channel(int(voice_channel_id))
            if channel and isinstance(channel, discord.VoiceChannel):
                if self.voice_client:
                    await self.voice_client.disconnect()
                
                self.voice_client = await channel.connect()
                logger.info(f"Joined voice channel: {channel.name}")
        except Exception as e:
            logger.error(f"Failed to join voice channel: {e}")
    
    async def on_voice_state_update(self, member, before, after):
        if member == self.user and after.channel is None:
            await self.join_voice_channel()

# Initialize bot
bot = TicketBot()

# Commands
@bot.tree.command(name="panel", description="Create a ticket panel")
@app_commands.default_permissions(administrator=True)
async def create_panel(interaction: discord.Interaction):
    """Create ticket panel command"""
    embed = discord.Embed(
        title="🎫 Ticket System",
        description=(
            "هل انت متأكد من فتح التذكرة ؟\n\n"
            "في حال الموافقة\n\n"
            "• المحتوى الموجود داخل التذكرة يعتبر قابل للنشر، وإنما لا يسمح بنشره وتسجيل أي إدعاء، وإنما لا يسمح بعمل نسخة أو التقاط صورة للشاشة نهائياً بدون إذن الإدارة.\n\n"
            "• يحق للإدارة الإعتراض على أي كلام يتم أخذه منك أثناء استخدام التذكرة، وسوف لن يتم الرد عليك عند ذلك.\n\n"
            "• سيتم استخدام هذه المحادثة كمرجع في المستقبل في حال عدم التزامك أثناء التحدث مع الإدارة.\n\n"
            "**Please select a type to open a ticket.**"
        ),
        color=TICKET_COLOR
    )
    
    view = TicketPanelView(bot)
    await interaction.channel.send(embed=embed, view=view)
    await interaction.response.send_message("✅ Ticket panel created!", ephemeral=True)

@bot.tree.command(name="stats", description="View ticket system statistics")
@app_commands.default_permissions(administrator=True)
async def ticket_stats(interaction: discord.Interaction):
    """View ticket statistics"""
    stats = bot.db.get_ticket_stats()
    
    embed = discord.Embed(
        title="📊 Ticket System Statistics",
        color=TICKET_COLOR
    )
    
    embed.add_field(name="Open Tickets", value=stats['open_tickets'], inline=True)
    embed.add_field(name="Closed Tickets", value=stats['closed_tickets'], inline=True)
    embed.add_field(name="Average Rating", value=f"{stats['avg_rating']}/5", inline=True)
    
    await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="set_support_role", description="Set the support role")
@app_commands.default_permissions(administrator=True)
async def set_support_role(interaction: discord.Interaction, role: discord.Role):
    """Set support role command"""
    bot.db.set_config('support_role_id', str(role.id))
    await interaction.response.send_message(f"✅ Support role set to {role.mention}", ephemeral=True)

@bot.tree.command(name="set_admin_role", description="Set the admin role")
@app_commands.default_permissions(administrator=True)
async def set_admin_role(interaction: discord.Interaction, role: discord.Role):
    """Set admin role command"""
    bot.db.set_config('admin_role_id', str(role.id))
    await interaction.response.send_message(f"✅ Admin role set to {role.mention}", ephemeral=True)

@bot.tree.command(name="set_staff_channel", description="Set the staff log channel")
@app_commands.default_permissions(administrator=True)
async def set_staff_channel(interaction: discord.Interaction, channel: discord.TextChannel):
    """Set staff channel command"""
    bot.db.set_config('staff_channel_id', str(channel.id))
    await interaction.response.send_message(f"✅ Staff channel set to {channel.mention}", ephemeral=True)

@bot.tree.command(name="set_voice_channel", description="Set the 24/7 voice channel")
@app_commands.default_permissions(administrator=True)
async def set_voice_channel(interaction: discord.Interaction, channel: discord.VoiceChannel):
    """Set voice channel command"""
    bot.db.set_config('voice_channel_id', str(channel.id))
    
    # Reconnect to new channel
    await bot.join_voice_channel()
    
    await interaction.response.send_message(f"✅ Voice channel set to {channel.mention}", ephemeral=True)

@bot.tree.command(name="config", description="View current bot configuration")
@app_commands.default_permissions(administrator=True)
async def view_config(interaction: discord.Interaction):
    """View configuration command"""
    support_role_id = bot.db.get_config('support_role_id')
    admin_role_id = bot.db.get_config('admin_role_id')
    staff_channel_id = bot.db.get_config