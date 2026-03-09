#!/usr/bin/env python3
"""
Thumbnail Generation System
Creates fallback thumbnails for media items
"""

import os
import subprocess
from pathlib import Path
from typing import Optional, Tuple
from PIL import Image, ImageDraw, ImageFont
import yaml
import random

class ThumbnailGenerator:
    """Generates thumbnails for media items"""
    
    def __init__(self, config_path: str = "config.yaml"):
        with open(config_path, 'r') as f:
            self.config = yaml.safe_load(f)
        
        self.media_root = Path(self.config['server']['media_root'])
        self.output_root = Path(self.config['server']['output_root'])
        self.cache_root = Path(self.config['server']['cache_root'])
        
        # Thumbnail settings
        self.thumbnail_size = (300, 450)  # Standard movie poster ratio
        self.quality = 85
        
        # Ensure directories exist
        self.cache_root.mkdir(parents=True, exist_ok=True)
        self.thumbnails_dir = self.output_root / "thumbnails"
        self.thumbnails_dir.mkdir(parents=True, exist_ok=True)
    
    def generate_video_thumbnail(self, video_path: str, output_path: str, timestamp: float = None) -> bool:
        """Generate thumbnail from video file"""
        try:
            # If no timestamp specified, use 10% into the video
            if timestamp is None:
                # Get video duration first
                duration = self.get_video_duration(video_path)
                if duration > 0:
                    timestamp = duration * 0.1  # 10% into the video
                else:
                    timestamp = 60  # Default to 1 minute
            
            # Build ffmpeg command
            cmd = [
                'ffmpeg',
                '-i', video_path,
                '-ss', str(timestamp),
                '-vframes', '1',
                '-vf', 'scale={}:{}'.format(self.thumbnail_size[0], self.thumbnail_size[1]),
                '-q:v', str(self.quality),
                '-y',
                output_path
            ]
            
            # Run ffmpeg
            result = subprocess.run(cmd, capture_output=True, text=True)
            
            if result.returncode == 0:
                print(f"Generated video thumbnail: {output_path}")
                return True
            else:
                print(f"ffmpeg error: {result.stderr}")
                return False
                
        except Exception as e:
            print(f"Error generating video thumbnail for {video_path}: {e}")
            return False
    
    def get_video_duration(self, video_path: str) -> float:
        """Get video duration using ffprobe"""
        try:
            cmd = [
                'ffprobe',
                '-v', 'error',
                '-show_entries', 'format=duration',
                '-of', 'default=noprint_wrappers=1:nokey=1',
                video_path
            ]
            
            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode == 0:
                return float(result.stdout.strip())
            
        except Exception:
            pass
        
        return 0.0
    
    def generate_fallback_thumbnail(self, title: str, year: Optional[int] = None, 
                                  is_series: bool = False) -> str:
        """Generate a fallback thumbnail with text"""
        try:
            # Create image
            img = Image.new('RGB', self.thumbnail_size, color='#2c3e50')
            draw = ImageDraw.Draw(img)
            
            # Try to load a nice font
            try:
                # Try system fonts
                font_paths = [
                    '/System/Library/Fonts/Helvetica.ttc',  # macOS
                    '/Windows/Fonts/arial.ttf',  # Windows
                    '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',  # Linux
                    '/usr/share/fonts/TTF/arial.ttf'  # Linux alternative
                ]
                
                title_font = None
                for font_path in font_paths:
                    if os.path.exists(font_path):
                        title_font = ImageFont.truetype(font_path, 32)
                        break
                
                if title_font is None:
                    title_font = ImageFont.load_default()
                
                subtitle_font = ImageFont.truetype(font_path, 20) if title_font else ImageFont.load_default()
                
            except Exception:
                title_font = ImageFont.load_default()
                subtitle_font = ImageFont.load_default()
            
            # Draw title
            title_lines = self.wrap_text(title, title_font, self.thumbnail_size[0] - 40)
            y_position = 50
            
            for line in title_lines:
                bbox = draw.textbbox((0, 0), line, font=title_font)
                text_width = bbox[2] - bbox[0]
                x_position = (self.thumbnail_size[0] - text_width) // 2
                
                draw.text((x_position, y_position), line, fill='white', font=title_font)
                y_position += 40
            
            # Draw year or series indicator
            if year:
                year_text = str(year)
            elif is_series:
                year_text = "TV SERIES"
            else:
                year_text = ""
            
            if year_text:
                bbox = draw.textbbox((0, 0), year_text, font=subtitle_font)
                text_width = bbox[2] - bbox[0]
                x_position = (self.thumbnail_size[0] - text_width) // 2
                
                draw.text((x_position, y_position + 20), year_text, 
                         fill='#3498db', font=subtitle_font)
            
            # Draw decorative elements
            self.draw_decorative_elements(draw, img)
            
            # Save thumbnail
            thumbnail_filename = f"fallback_{hash(title)}_{year or 'series'}.jpg"
            thumbnail_path = self.thumbnails_dir / thumbnail_filename
            
            img.save(thumbnail_path, 'JPEG', quality=self.quality)
            print(f"Generated fallback thumbnail: {thumbnail_path}")
            
            return str(thumbnail_path)
            
        except Exception as e:
            print(f"Error generating fallback thumbnail for {title}: {e}")
            return self.get_default_thumbnail()
    
    def wrap_text(self, text: str, font, max_width: int) -> list:
        """Wrap text to fit within max_width"""
        words = text.split()
        lines = []
        current_line = []
        
        for word in words:
            test_line = ' '.join(current_line + [word])
            bbox = font.getbbox(test_line)
            text_width = bbox[2] - bbox[0]
            
            if text_width <= max_width:
                current_line.append(word)
            else:
                if current_line:
                    lines.append(' '.join(current_line))
                    current_line = [word]
                else:
                    # Word is too long, truncate it
                    while len(word) > 1:
                        test_line = word + '...'
                        bbox = font.getbbox(test_line)
                        text_width = bbox[2] - bbox[0]
                        if text_width <= max_width:
                            current_line.append(test_line)
                            break
                        word = word[:-1]
                    else:
                        current_line.append(word)
        
        if current_line:
            lines.append(' '.join(current_line))
        
        return lines[:3]  # Limit to 3 lines
    
    def draw_decorative_elements(self, draw, img):
        """Draw decorative elements on thumbnail"""
        width, height = self.thumbnail_size
        
        # Draw border
        border_color = '#34495e'
        draw.rectangle([5, 5, width-5, height-5], outline=border_color, width=2)
        
        # Draw play button icon
        play_size = 40
        play_x = (width - play_size) // 2
        play_y = height - 80
        
        # Triangle for play button
        play_points = [
            (play_x, play_y),
            (play_x + play_size, play_y + play_size // 2),
            (play_x, play_y + play_size)
        ]
        draw.polygon(play_points, fill='#3498db')
        
        # Draw random pattern in background
        random.seed(hash(str(img)))  # Consistent pattern for same title
        for _ in range(20):
            x = random.randint(10, width - 10)
            y = random.randint(10, height - 10)
            size = random.randint(2, 5)
            opacity = random.randint(20, 60)
            color = f'rgba(52, 152, 219, {opacity})'
            
            draw.ellipse([x, y, x + size, y + size], fill=color, outline='')
    
    def get_default_thumbnail(self) -> str:
        """Get path to default thumbnail"""
        default_path = self.thumbnails_dir / "default.jpg"
        
        if not default_path.exists():
            self.create_default_thumbnail(default_path)
        
        return str(default_path)
    
    def create_default_thumbnail(self, output_path: Path):
        """Create a default thumbnail"""
        try:
            img = Image.new('RGB', self.thumbnail_size, color='#2c3e50')
            draw = ImageDraw.Draw(img)
            
            # Draw film strip pattern
            for i in range(0, self.thumbnail_size[1], 30):
                draw.rectangle([0, i, self.thumbnail_size[0], i + 15], fill='#34495e')
            
            # Draw center icon
            center_x = self.thumbnail_size[0] // 2
            center_y = self.thumbnail_size[1] // 2
            
            # Play button
            play_size = 60
            play_points = [
                (center_x - play_size // 2, center_y - play_size // 2),
                (center_x + play_size // 2, center_y),
                (center_x - play_size // 2, center_y + play_size // 2)
            ]
            draw.polygon(play_points, fill='#3498db')
            
            # Add text
            try:
                font = ImageFont.load_default()
                text = "No Thumbnail"
                bbox = draw.textbbox((0, 0), text, font=font)
                text_width = bbox[2] - bbox[0]
                x = (self.thumbnail_size[0] - text_width) // 2
                y = center_y + play_size // 2 + 20
                draw.text((x, y), text, fill='white', font=font)
            except Exception:
                pass
            
            img.save(output_path, 'JPEG', quality=self.quality)
            print(f"Created default thumbnail: {output_path}")
            
        except Exception as e:
            print(f"Error creating default thumbnail: {e}")
    
    def get_thumbnail_for_media(self, media_directory: Path, title: str, 
                              year: Optional[int] = None, is_series: bool = False) -> str:
        """Get or create thumbnail for a media item"""
        media_id = media_directory.name
        thumbnail_path = self.thumbnails_dir / f"{media_id}.jpg"
        
        # Check if thumbnail already exists
        if thumbnail_path.exists():
            return str(thumbnail_path)
        
        # Try to generate from video file
        video_files = list(media_directory.glob("*.mp4")) + \
                     list(media_directory.glob("*.mkv")) + \
                     list(media_directory.glob("*.avi"))
        
        if video_files:
            video_file = video_files[0]  # Use first video file
            if self.generate_video_thumbnail(str(video_file), str(thumbnail_path)):
                return str(thumbnail_path)
        
        # Generate fallback thumbnail
        return self.generate_fallback_thumbnail(title, year, is_series)
    
    def batch_generate_thumbnails(self, media_items):
        """Generate thumbnails for multiple media items"""
        print(f"Generating thumbnails for {len(media_items)} media items...")
        
        for item in media_items:
            try:
                media_dir = Path(item.path)
                thumbnail_path = self.get_thumbnail_for_media(
                    media_dir, item.title, item.year, item.is_series
                )
                print(f"Thumbnail for {item.title}: {thumbnail_path}")
                
            except Exception as e:
                print(f"Error generating thumbnail for {item.title}: {e}")
        
        print("Thumbnail generation completed")
    
    def cleanup_unused_thumbnails(self, active_media_ids):
        """Remove thumbnails for media items that no longer exist"""
        existing_thumbnails = set()
        for thumbnail_file in self.thumbnails_dir.glob("*.jpg"):
            if thumbnail_file.stem != "default" and not thumbnail_file.stem.startswith("fallback_"):
                existing_thumbnails.add(thumbnail_file.stem)
        
        # Remove unused thumbnails
        unused_thumbnails = existing_thumbnails - set(active_media_ids)
        for thumbnail_id in unused_thumbnails:
            thumbnail_path = self.thumbnails_dir / f"{thumbnail_id}.jpg"
            try:
                thumbnail_path.unlink()
                print(f"Removed unused thumbnail: {thumbnail_path}")
            except Exception as e:
                print(f"Error removing thumbnail {thumbnail_path}: {e}")

if __name__ == "__main__":
    # Test thumbnail generation
    generator = ThumbnailGenerator()
    
    # Test fallback thumbnail
    fallback = generator.generate_fallback_thumbnail("Test Movie", 2023)
    print(f"Fallback thumbnail: {fallback}")
    
    # Test with actual video if available
    test_video = "test.mp4"  # Replace with actual video path
    if os.path.exists(test_video):
        output = "test_thumbnail.jpg"
        success = generator.generate_video_thumbnail(test_video, output)
        print(f"Video thumbnail generation: {'Success' if success else 'Failed'}")
