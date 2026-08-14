#!/usr/bin/env python3
"""
Video Transcoding System
Handles automatic transcoding of incompatible video formats
"""

import os
import subprocess
import threading
import queue
import json
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass
from datetime import datetime
import yaml
import time

@dataclass
class TranscodeJob:
    """Represents a transcoding job"""
    job_id: str
    input_path: str
    output_path: str
    priority: int
    created_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    status: str = "pending"  # pending, running, completed, failed
    progress: float = 0.0
    error_message: Optional[str] = None
    worker_id: Optional[str] = None

@dataclass
class VideoInfo:
    """Video file information"""
    path: str
    format: str
    codec: str
    resolution: Tuple[int, int]
    bitrate: int
    duration: float
    size: int
    audio_codec: str
    audio_bitrate: int
    compatible: bool

class TranscodeManager:
    """Manages video transcoding operations"""
    
    def __init__(self, config_path: str = "config.yaml"):
        with open(config_path, 'r') as f:
            self.config = yaml.safe_load(f)
        
        self.transcode_config = self.config.get('transcoding', {})
        self.enabled = self.transcode_config.get('enabled', True)
        self.max_workers = self.transcode_config.get('max_workers', 4)
        
        # Transcoding settings
        self.target_codec = self.transcode_config.get('target_codec', 'h264')
        self.target_resolution = self.transcode_config.get('target_resolution', '1920x1080')
        self.target_bitrate = self.transcode_config.get('target_bitrate', '2000k')
        self.audio_codec = self.transcode_config.get('audio_codec', 'aac')
        self.audio_bitrate = self.transcode_config.get('audio_bitrate', '128k')
        
        # Job management
        self.job_queue = queue.PriorityQueue()
        self.active_jobs: Dict[str, TranscodeJob] = {}
        self.completed_jobs: List[TranscodeJob] = []
        self.workers: List[threading.Thread] = []
        
        # State
        self.running = False
        self.job_counter = 0
        
        # Directories
        self.media_root = Path(self.config['server']['media_root'])
        self.transcode_root = Path(self.config['server'].get('cache_root', './cache')) / "transcoded"
        self.transcode_root.mkdir(parents=True, exist_ok=True)
    
    def start(self):
        """Start the transcoding manager"""
        if not self.enabled:
            print("Transcoding is disabled")
            return
        
        self.running = True
        
        # Start worker threads
        for i in range(self.max_workers):
            worker = threading.Thread(target=self._worker_loop, name=f"transcode-worker-{i}")
            worker.daemon = True
            worker.start()
            self.workers.append(worker)
        
        print(f"Started transcoding manager with {self.max_workers} workers")
    
    def stop(self):
        """Stop the transcoding manager"""
        self.running = False
        
        # Wait for workers to finish
        for worker in self.workers:
            worker.join(timeout=5)
        
        print("Transcoding manager stopped")
    
    def _worker_loop(self):
        """Main worker loop"""
        worker_name = threading.current_thread().name
        
        while self.running:
            try:
                # Get job from queue (blocking)
                priority, job_id = self.job_queue.get(timeout=1)
                job = self.active_jobs.get(job_id)
                
                if not job:
                    continue
                
                # Process job
                self._process_job(job, worker_name)
                
            except queue.Empty:
                continue
            except Exception as e:
                print(f"Worker {worker_name} error: {e}")
    
    def _process_job(self, job: TranscodeJob, worker_name: str):
        """Process a single transcoding job"""
        job.status = "running"
        job.started_at = datetime.now()
        job.worker_id = worker_name
        
        try:
            # Create output directory
            os.makedirs(os.path.dirname(job.output_path), exist_ok=True)
            
            # Build ffmpeg command
            cmd = self._build_ffmpeg_command(job.input_path, job.output_path)
            
            # Run transcoding
            self._run_ffmpeg(cmd, job)
            
            # Mark as completed
            job.status = "completed"
            job.completed_at = datetime.now()
            job.progress = 100.0
            
            print(f"Transcoding completed: {job.input_path} -> {job.output_path}")
            
        except Exception as e:
            job.status = "failed"
            job.error_message = str(e)
            print(f"Transcoding failed: {job.input_path} - {e}")
        
        finally:
            # Move job to completed list
            if job.job_id in self.active_jobs:
                del self.active_jobs[job.job_id]
            self.completed_jobs.append(job)
    
    def _build_ffmpeg_command(self, input_path: str, output_path: str) -> List[str]:
        """Build ffmpeg command for transcoding"""
        cmd = [
            'ffmpeg',
            '-i', input_path,
            
            # Video settings
            '-c:v', self.target_codec,
            '-b:v', self.target_bitrate,
            '-maxrate', f"{int(self.target_bitrate[:-1]) * 1.5}k",
            '-bufsize', f"{int(self.target_bitrate[:-1]) * 3}k",
            
            # Resolution
            '-vf', f"scale={self.target_resolution}",
            
            # Audio settings
            '-c:a', self.audio_codec,
            '-b:a', self.audio_bitrate,
            
            # Compatibility settings
            '-movflags', '+faststart',  # For web streaming
            '-pix_fmt', 'yuv420p',     # Maximum compatibility
            
            # Performance settings
            '-threads', '0',           # Auto threads
            '-preset', 'medium',       # Balance speed/quality
            
            # Output
            '-y',                      # Overwrite output
            output_path
        ]
        
        return cmd
    
    def _run_ffmpeg(self, cmd: List[str], job: TranscodeJob):
        """Run ffmpeg command and monitor progress"""
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            bufsize=1
        )
        
        # Parse ffmpeg output for progress
        duration = None
        for line in iter(process.stdout.readline, ''):
            if not line:
                break
            
            # Extract duration
            if duration is None:
                if "Duration:" in line:
                    time_str = line.split("Duration:")[1].split(",")[0].strip()
                    duration = self._parse_time(time_str)
                continue
            
            # Extract progress
            if "time=" in line:
                time_str = line.split("time=")[1].split()[0].strip()
                current_time = self._parse_time(time_str)
                
                if duration and current_time:
                    job.progress = min((current_time / duration) * 100, 99.0)
        
        # Wait for process to complete
        return_code = process.wait()
        
        if return_code != 0:
            raise subprocess.CalledProcessError(return_code, cmd)
    
    def _parse_time(self, time_str: str) -> float:
        """Parse time string (HH:MM:SS.ms) to seconds"""
        try:
            parts = time_str.split(':')
            hours = int(parts[0])
            minutes = int(parts[1])
            seconds = float(parts[2])
            return hours * 3600 + minutes * 60 + seconds
        except:
            return 0.0
    
    def get_video_info(self, video_path: str) -> VideoInfo:
        """Get video information using ffprobe"""
        try:
            # Get video stream info
            cmd = [
                'ffprobe',
                '-v', 'error',
                '-select_streams', 'v:0',
                '-show_entries', 'stream=codec_name,width,height,bit_rate,duration',
                '-show_entries', 'format=size,duration',
                '-of', 'json',
                video_path
            ]
            
            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode != 0:
                raise Exception(f"ffprobe failed: {result.stderr}")
            
            import json
            probe_data = json.loads(result.stdout)
            
            # Extract video info
            video_stream = probe_data['streams'][0]
            format_info = probe_data['format']
            
            codec = video_stream.get('codec_name', '')
            width = int(video_stream.get('width', 0))
            height = int(video_stream.get('height', 0))
            video_bitrate = int(video_stream.get('bit_rate', 0)) or 0
            duration = float(video_stream.get('duration', format_info.get('duration', 0)))
            size = int(format_info.get('size', 0))
            
            # Get audio info
            audio_cmd = [
                'ffprobe',
                '-v', 'error',
                '-select_streams', 'a:0',
                '-show_entries', 'stream=codec_name,bit_rate',
                '-of', 'json',
                video_path
            ]
            
            audio_result = subprocess.run(audio_cmd, capture_output=True, text=True)
            audio_codec = 'unknown'
            audio_bitrate = 0
            
            if audio_result.returncode == 0:
                audio_data = json.loads(audio_result.stdout)
                if audio_data.get('streams'):
                    audio_stream = audio_data['streams'][0]
                    audio_codec = audio_stream.get('codec_name', 'unknown')
                    audio_bitrate = int(audio_stream.get('bit_rate', 0)) or 0
            
            # Check compatibility
            compatible = self._is_compatible(codec, width, height, video_bitrate, audio_codec)
            
            return VideoInfo(
                path=video_path,
                format=Path(video_path).suffix.lower(),
                codec=codec,
                resolution=(width, height),
                bitrate=video_bitrate,
                duration=duration,
                size=size,
                audio_codec=audio_codec,
                audio_bitrate=audio_bitrate,
                compatible=compatible
            )
            
        except Exception as e:
            print(f"Error getting video info for {video_path}: {e}")
            return VideoInfo(
                path=video_path,
                format=Path(video_path).suffix.lower(),
                codec='unknown',
                resolution=(0, 0),
                bitrate=0,
                duration=0,
                size=0,
                audio_codec='unknown',
                audio_bitrate=0,
                compatible=False
            )
    
    def _is_compatible(self, video_codec: str, width: int, height: int, 
                      video_bitrate: int, audio_codec: str) -> bool:
        """Check if video is compatible with target devices"""
        # Compatible video codecs
        compatible_video_codecs = ['h264', 'avc', 'mpeg4', 'vp8', 'vp9']
        
        # Compatible audio codecs
        compatible_audio_codecs = ['aac', 'mp3', 'ac3', 'eac3']
        
        # Check video codec
        if video_codec not in compatible_video_codecs:
            return False
        
        # Check audio codec
        if audio_codec not in compatible_audio_codecs:
            return False
        
        # Check resolution (too high might cause issues)
        max_width, max_height = map(int, self.target_resolution.split('x'))
        if width > max_width or height > max_height:
            return False
        
        # Check bitrate (too high might cause streaming issues)
        target_bitrate_num = int(self.target_bitrate[:-1]) * 1000  # Convert to bps
        if video_bitrate > target_bitrate_num * 2:  # Allow 2x target
            return False
        
        return True
    
    def should_transcode(self, video_info: VideoInfo) -> bool:
        """Determine if a video should be transcoded"""
        if not self.enabled:
            return False
        
        # Don't transcode if already compatible
        if video_info.compatible:
            return False
        
        # Don't transcode very small files
        if video_info.size < 50 * 1024 * 1024:  # 50MB
            return False
        
        # Don't transcode if already transcoding
        for job in self.active_jobs.values():
            if job.input_path == video_info.path:
                return False
        
        return True
    
    def add_transcode_job(self, video_path: str, priority: int = 5) -> Optional[str]:
        """Add a video to the transcoding queue"""
        if not self.enabled:
            return None
        
        # Check if already queued or processing
        for job in self.active_jobs.values():
            if job.input_path == video_path:
                return job.job_id
        
        # Check if already completed
        for job in self.completed_jobs:
            if job.input_path == video_path and job.status == "completed":
                return job.job_id
        
        # Generate output path
        video_name = Path(video_path).stem
        output_dir = self.transcode_root / Path(video_path).parent.relative_to(self.media_root)
        output_path = output_dir / f"{video_name}_transcoded.mp4"
        
        # Create job
        self.job_counter += 1
        job_id = f"job_{self.job_counter}"
        
        job = TranscodeJob(
            job_id=job_id,
            input_path=video_path,
            output_path=str(output_path),
            priority=priority,
            created_at=datetime.now()
        )
        
        self.active_jobs[job_id] = job
        self.job_queue.put((-priority, job_id))  # Negative for max-heap behavior
        
        print(f"Added transcoding job: {video_path}")
        return job_id
    
    def get_job_status(self, job_id: str) -> Optional[Dict]:
        """Get status of a specific job"""
        job = self.active_jobs.get(job_id)
        if not job:
            # Check completed jobs
            for completed_job in self.completed_jobs:
                if completed_job.job_id == job_id:
                    job = completed_job
                    break
        
        if not job:
            return None
        
        return {
            'job_id': job.job_id,
            'input_path': job.input_path,
            'output_path': job.output_path,
            'status': job.status,
            'progress': job.progress,
            'created_at': job.created_at.isoformat(),
            'started_at': job.started_at.isoformat() if job.started_at else None,
            'completed_at': job.completed_at.isoformat() if job.completed_at else None,
            'error_message': job.error_message,
            'worker_id': job.worker_id
        }
    
    def get_queue_status(self) -> Dict:
        """Get overall queue status"""
        return {
            'enabled': self.enabled,
            'running': self.running,
            'active_workers': len(self.workers),
            'pending_jobs': len([j for j in self.active_jobs.values() if j.status == 'pending']),
            'running_jobs': len([j for j in self.active_jobs.values() if j.status == 'running']),
            'completed_jobs': len(self.completed_jobs),
            'failed_jobs': len([j for j in self.completed_jobs if j.status == 'failed'])
        }
    
    def process_media_library(self, media_items: List):
        """Process media library and add transcoding jobs as needed"""
        if not self.enabled:
            return
        
        for item in media_items:
            for video_file in item.video_files:
                video_info = self.get_video_info(video_file.path)
                
                if self.should_transcode(video_info):
                    self.add_transcode_job(video_file.path, priority=5)

if __name__ == "__main__":
    # Test transcoding
    manager = TranscodeManager()
    manager.start()
    
    # Test video info
    test_video = "test.mp4"  # Replace with actual video path
    if os.path.exists(test_video):
        info = manager.get_video_info(test_video)
        print(f"Video info: {info}")
        
        if manager.should_transcode(info):
            job_id = manager.add_transcode_job(test_video)
            print(f"Added job: {job_id}")
    
    # Keep running for a bit
    time.sleep(5)
    manager.stop()
