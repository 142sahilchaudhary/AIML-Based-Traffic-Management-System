-- =====================================================================
-- MySQL Schema: traffic_management_system
-- AIML-Based Traffic Management System — Vadodara, Gujarat, India
-- =====================================================================

CREATE DATABASE IF NOT EXISTS traffic_management_system
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE traffic_management_system;

CREATE TABLE IF NOT EXISTS camera_sources (
    id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    source_type VARCHAR(32) NOT NULL,
    location VARCHAR(180) NOT NULL DEFAULT 'Vadodara, Gujarat, India',
    device_index INT NULL,
    masked_url VARCHAR(512) NULL,
    is_live TINYINT(1) NOT NULL DEFAULT 0,
    is_active TINYINT(1) NOT NULL DEFAULT 0,
    status VARCHAR(64) NOT NULL DEFAULT 'DISCONNECTED',
    last_connected_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS detection_sessions (
    id INT AUTO_INCREMENT PRIMARY KEY,
    session_code VARCHAR(64) NOT NULL UNIQUE,
    camera_source_id INT NULL,
    detection_mode VARCHAR(32) NOT NULL,
    source_label VARCHAR(255) NOT NULL,
    location VARCHAR(180) NOT NULL DEFAULT 'Vadodara, Gujarat, India',
    model_name VARCHAR(64) NOT NULL DEFAULT 'yolov8n.pt',
    device_used VARCHAR(24) NOT NULL DEFAULT 'cpu',
    confidence_threshold FLOAT NOT NULL DEFAULT 0.35,
    image_size INT NOT NULL DEFAULT 640,
    is_live TINYINT(1) NOT NULL DEFAULT 0,
    status VARCHAR(32) NOT NULL DEFAULT 'RUNNING',
    total_crossings INT NOT NULL DEFAULT 0,
    cars_count INT NOT NULL DEFAULT 0,
    motorcycles_count INT NOT NULL DEFAULT 0,
    buses_count INT NOT NULL DEFAULT 0,
    trucks_count INT NOT NULL DEFAULT 0,
    avg_fps FLOAT NOT NULL DEFAULT 0.0,
    frames_processed INT NOT NULL DEFAULT 0,
    started_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ended_at DATETIME NULL,
    notes TEXT NULL,
    INDEX ix_detection_sessions_mode (detection_mode),
    INDEX ix_detection_sessions_started (started_at),
    CONSTRAINT fk_sessions_camera FOREIGN KEY (camera_source_id)
        REFERENCES camera_sources(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS vehicles (
    id INT AUTO_INCREMENT PRIMARY KEY,
    session_id INT NOT NULL,
    tracking_id INT NOT NULL,
    category VARCHAR(32) NOT NULL,
    coco_class_id INT NOT NULL,
    confidence FLOAT NOT NULL,
    camera_source VARCHAR(180) NOT NULL DEFAULT 'unknown',
    detection_mode VARCHAR(32) NOT NULL,
    is_live TINYINT(1) NOT NULL DEFAULT 0,
    crossed_line TINYINT(1) NOT NULL DEFAULT 1,
    crossing_direction VARCHAR(32) NULL,
    bbox_x1 INT NULL,
    bbox_y1 INT NULL,
    bbox_x2 INT NULL,
    bbox_y2 INT NULL,
    detected_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX ix_vehicles_session_track (session_id, tracking_id),
    INDEX ix_vehicles_category_ts (category, detected_at),
    INDEX ix_vehicles_detected_at (detected_at),
    CONSTRAINT fk_vehicles_session FOREIGN KEY (session_id)
        REFERENCES detection_sessions(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS traffic_records (
    id INT AUTO_INCREMENT PRIMARY KEY,
    session_id INT NULL,
    camera_source VARCHAR(180) NOT NULL DEFAULT 'unknown',
    detection_mode VARCHAR(32) NOT NULL,
    is_live TINYINT(1) NOT NULL DEFAULT 0,
    location VARCHAR(180) NOT NULL DEFAULT 'Vadodara, Gujarat, India',
    active_vehicles INT NOT NULL DEFAULT 0,
    total_crossings INT NOT NULL DEFAULT 0,
    cars INT NOT NULL DEFAULT 0,
    motorcycles INT NOT NULL DEFAULT 0,
    buses INT NOT NULL DEFAULT 0,
    trucks INT NOT NULL DEFAULT 0,
    fps FLOAT NOT NULL DEFAULT 0.0,
    density_level VARCHAR(24) NOT NULL DEFAULT 'LOW',
    density_percentage FLOAT NOT NULL DEFAULT 0.0,
    recorded_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX ix_traffic_records_mode_ts (detection_mode, recorded_at),
    CONSTRAINT fk_records_session FOREIGN KEY (session_id)
        REFERENCES detection_sessions(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS traffic_density (
    id INT AUTO_INCREMENT PRIMARY KEY,
    session_id INT NULL,
    camera_source VARCHAR(180) NOT NULL DEFAULT 'unknown',
    detection_mode VARCHAR(32) NOT NULL DEFAULT 'NONE',
    is_live TINYINT(1) NOT NULL DEFAULT 0,
    vehicle_count INT NOT NULL DEFAULT 0,
    occupancy_percentage FLOAT NOT NULL DEFAULT 0.0,
    density_percentage FLOAT NOT NULL DEFAULT 0.0,
    density_level VARCHAR(24) NOT NULL DEFAULT 'LOW',
    congestion_warning TINYINT(1) NOT NULL DEFAULT 0,
    warning_message VARCHAR(255) NULL,
    measured_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX ix_traffic_density_measured (measured_at),
    CONSTRAINT fk_density_session FOREIGN KEY (session_id)
        REFERENCES detection_sessions(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS traffic_signals (
    id INT AUTO_INCREMENT PRIMARY KEY,
    direction VARCHAR(16) NOT NULL UNIQUE,
    state VARCHAR(16) NOT NULL DEFAULT 'RED',
    allocated_green_seconds INT NOT NULL DEFAULT 20,
    remaining_seconds INT NOT NULL DEFAULT 0,
    vehicle_count_input INT NOT NULL DEFAULT 0,
    wait_cycles INT NOT NULL DEFAULT 0,
    is_simulation TINYINT(1) NOT NULL DEFAULT 1,
    is_emergency_override TINYINT(1) NOT NULL DEFAULT 0,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS signal_history (
    id INT AUTO_INCREMENT PRIMARY KEY,
    direction VARCHAR(16) NOT NULL,
    previous_state VARCHAR(16) NOT NULL,
    new_state VARCHAR(16) NOT NULL,
    green_duration_seconds INT NOT NULL DEFAULT 0,
    vehicle_count_basis INT NOT NULL DEFAULT 0,
    reason VARCHAR(120) NOT NULL DEFAULT 'ADAPTIVE_CYCLE',
    data_basis VARCHAR(32) NOT NULL DEFAULT 'SIMULATION',
    changed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX ix_signal_history_dir (direction),
    INDEX ix_signal_history_changed (changed_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS emergency_alerts (
    id INT AUTO_INCREMENT PRIMARY KEY,
    vehicle_type VARCHAR(32) NOT NULL,
    direction VARCHAR(16) NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'ACTIVE',
    registration_mode VARCHAR(32) NOT NULL DEFAULT 'MANUAL_SIMULATION',
    description VARCHAR(255) NULL,
    activated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    cleared_at DATETIME NULL,
    duration_seconds INT NULL,
    INDEX ix_emergency_alerts_activated (activated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS system_settings (
    id INT AUTO_INCREMENT PRIMARY KEY,
    `key` VARCHAR(100) NOT NULL UNIQUE,
    value TEXT NOT NULL,
    category VARCHAR(48) NOT NULL DEFAULT 'general',
    description VARCHAR(255) NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS users (
    id INT AUTO_INCREMENT PRIMARY KEY,
    full_name VARCHAR(120) NOT NULL,
    email VARCHAR(180) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    is_active TINYINT(1) NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_login_at DATETIME NULL,
    INDEX ix_users_email (email)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
