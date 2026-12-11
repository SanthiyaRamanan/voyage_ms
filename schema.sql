-- Matches the original MySQL schema exactly (same column order), so data dumps import cleanly.
-- Run against the database in your connection (DB_NAME). Safe to run many times.

CREATE TABLE IF NOT EXISTS `companies` (
  `id` int NOT NULL AUTO_INCREMENT,
  `company_id` varchar(10) DEFAULT NULL,
  `name` varchar(120) NOT NULL,
  `company_type` enum('Cargo','Passenger') NOT NULL DEFAULT 'Cargo',
  `country` varchar(60) DEFAULT NULL,
  `city` varchar(60) DEFAULT NULL,
  `address` varchar(255) DEFAULT NULL,
  `email` varchar(120) DEFAULT NULL,
  `phone` varchar(30) DEFAULT NULL,
  `logo` varchar(255) DEFAULT NULL,
  `status` enum('Pending','Approved','Rejected','Suspended') NOT NULL DEFAULT 'Pending',
  `created_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `company_id` (`company_id`)
);

CREATE TABLE IF NOT EXISTS `users` (
  `id` int NOT NULL AUTO_INCREMENT,
  `company_id` int DEFAULT NULL,
  `role` enum('super_admin','company_admin','customer','captain') NOT NULL,
  `full_name` varchar(120) NOT NULL,
  `employee_id` varchar(40) DEFAULT NULL,
  `email` varchar(120) DEFAULT NULL,
  `mobile` varchar(30) DEFAULT NULL,
  `license_no` varchar(60) DEFAULT NULL,
  `username` varchar(60) NOT NULL,
  `password_hash` varchar(255) NOT NULL,
  `is_active` tinyint(1) NOT NULL DEFAULT '1',
  `created_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `username` (`username`),
  KEY `company_id` (`company_id`),
  CONSTRAINT `users_ibfk_1` FOREIGN KEY (`company_id`) REFERENCES `companies` (`id`)
);

CREATE TABLE IF NOT EXISTS `ports` (
  `id` int NOT NULL AUTO_INCREMENT,
  `name` varchar(80) NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `name` (`name`)
);

CREATE TABLE IF NOT EXISTS `ships` (
  `id` int NOT NULL AUTO_INCREMENT,
  `company_id` int NOT NULL,
  `ship_id` varchar(10) NOT NULL,
  `name` varchar(120) NOT NULL,
  `ship_type` varchar(60) DEFAULT NULL,
  `reg_no` varchar(60) DEFAULT NULL,
  `capacity` decimal(12,2) DEFAULT NULL,
  `current_port_id` int DEFAULT NULL,
  `status` enum('Available','Assigned','On Voyage','Inactive') NOT NULL DEFAULT 'Available',
  `route_from_id` int DEFAULT NULL,
  `route_to_id` int DEFAULT NULL,
  `depart_time` time DEFAULT NULL,
  `arrive_time` time DEFAULT NULL,
  `arrive_day` int NOT NULL DEFAULT '0',
  PRIMARY KEY (`id`),
  UNIQUE KEY `ship_id` (`ship_id`),
  KEY `company_id` (`company_id`),
  KEY `current_port_id` (`current_port_id`),
  CONSTRAINT `ships_ibfk_1` FOREIGN KEY (`company_id`) REFERENCES `companies` (`id`),
  CONSTRAINT `ships_ibfk_2` FOREIGN KEY (`current_port_id`) REFERENCES `ports` (`id`)
);

CREATE TABLE IF NOT EXISTS `captain_assignments` (
  `id` int NOT NULL AUTO_INCREMENT,
  `company_id` int NOT NULL,
  `ship_id` int NOT NULL,
  `captain_id` int NOT NULL,
  `active` tinyint(1) NOT NULL DEFAULT '1',
  `started_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  `ended_at` timestamp NULL DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `company_id` (`company_id`),
  KEY `ship_id` (`ship_id`),
  KEY `captain_id` (`captain_id`),
  CONSTRAINT `captain_assignments_ibfk_1` FOREIGN KEY (`company_id`) REFERENCES `companies` (`id`),
  CONSTRAINT `captain_assignments_ibfk_2` FOREIGN KEY (`ship_id`) REFERENCES `ships` (`id`),
  CONSTRAINT `captain_assignments_ibfk_3` FOREIGN KEY (`captain_id`) REFERENCES `users` (`id`)
);

CREATE TABLE IF NOT EXISTS `bookings` (
  `id` int NOT NULL AUTO_INCREMENT,
  `company_id` int NOT NULL,
  `customer_id` int NOT NULL,
  `ship_id` int DEFAULT NULL,
  `source_port_id` int NOT NULL,
  `dest_port_id` int NOT NULL,
  `booking_type` enum('Cargo','Travel') NOT NULL DEFAULT 'Cargo',
  `description` varchar(255) DEFAULT NULL,
  `weight` decimal(12,2) DEFAULT NULL,
  `preferred_date` date DEFAULT NULL,
  `status` enum('Pending','Approved','Rejected','Cancelled') NOT NULL DEFAULT 'Pending',
  `created_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `company_id` (`company_id`),
  KEY `customer_id` (`customer_id`),
  KEY `ship_id` (`ship_id`),
  KEY `source_port_id` (`source_port_id`),
  KEY `dest_port_id` (`dest_port_id`),
  CONSTRAINT `bookings_ibfk_1` FOREIGN KEY (`company_id`) REFERENCES `companies` (`id`),
  CONSTRAINT `bookings_ibfk_2` FOREIGN KEY (`customer_id`) REFERENCES `users` (`id`),
  CONSTRAINT `bookings_ibfk_3` FOREIGN KEY (`ship_id`) REFERENCES `ships` (`id`),
  CONSTRAINT `bookings_ibfk_4` FOREIGN KEY (`source_port_id`) REFERENCES `ports` (`id`),
  CONSTRAINT `bookings_ibfk_5` FOREIGN KEY (`dest_port_id`) REFERENCES `ports` (`id`)
);

CREATE TABLE IF NOT EXISTS `cargo` (
  `id` int NOT NULL AUTO_INCREMENT,
  `company_id` int NOT NULL,
  `booking_id` int NOT NULL,
  `status` enum('Requested','Approved','Awaiting Loading','Loading','Loaded','In Transit','Arrived','Unloading','Delivered') NOT NULL DEFAULT 'Requested',
  PRIMARY KEY (`id`),
  UNIQUE KEY `booking_id` (`booking_id`),
  KEY `company_id` (`company_id`),
  CONSTRAINT `cargo_ibfk_1` FOREIGN KEY (`company_id`) REFERENCES `companies` (`id`),
  CONSTRAINT `cargo_ibfk_2` FOREIGN KEY (`booking_id`) REFERENCES `bookings` (`id`)
);

CREATE TABLE IF NOT EXISTS `voyages` (
  `id` int NOT NULL AUTO_INCREMENT,
  `company_id` int NOT NULL,
  `booking_id` int NOT NULL,
  `ship_id` int NOT NULL,
  `source_port_id` int NOT NULL,
  `dest_port_id` int NOT NULL,
  `departure_date` date DEFAULT NULL,
  `eta` date DEFAULT NULL,
  `status` enum('Planned','Ready','In Transit','Delayed','Arrived','Completed','Cancelled') NOT NULL DEFAULT 'Planned',
  `created_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `booking_id` (`booking_id`),
  KEY `company_id` (`company_id`),
  KEY `ship_id` (`ship_id`),
  KEY `source_port_id` (`source_port_id`),
  KEY `dest_port_id` (`dest_port_id`),
  CONSTRAINT `voyages_ibfk_1` FOREIGN KEY (`company_id`) REFERENCES `companies` (`id`),
  CONSTRAINT `voyages_ibfk_2` FOREIGN KEY (`booking_id`) REFERENCES `bookings` (`id`),
  CONSTRAINT `voyages_ibfk_3` FOREIGN KEY (`ship_id`) REFERENCES `ships` (`id`),
  CONSTRAINT `voyages_ibfk_4` FOREIGN KEY (`source_port_id`) REFERENCES `ports` (`id`),
  CONSTRAINT `voyages_ibfk_5` FOREIGN KEY (`dest_port_id`) REFERENCES `ports` (`id`)
);

CREATE TABLE IF NOT EXISTS `voyage_updates` (
  `id` int NOT NULL AUTO_INCREMENT,
  `company_id` int NOT NULL,
  `voyage_id` int NOT NULL,
  `status` varchar(30) DEFAULT NULL,
  `latitude` decimal(9,6) DEFAULT NULL,
  `longitude` decimal(9,6) DEFAULT NULL,
  `note` varchar(255) DEFAULT NULL,
  `photo` varchar(255) DEFAULT NULL,
  `created_by` int NOT NULL,
  `created_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `company_id` (`company_id`),
  KEY `voyage_id` (`voyage_id`),
  KEY `created_by` (`created_by`),
  CONSTRAINT `voyage_updates_ibfk_1` FOREIGN KEY (`company_id`) REFERENCES `companies` (`id`),
  CONSTRAINT `voyage_updates_ibfk_2` FOREIGN KEY (`voyage_id`) REFERENCES `voyages` (`id`),
  CONSTRAINT `voyage_updates_ibfk_3` FOREIGN KEY (`created_by`) REFERENCES `users` (`id`)
);

CREATE TABLE IF NOT EXISTS `subscriptions` (
  `id` int NOT NULL AUTO_INCREMENT,
  `company_id` int NOT NULL,
  `trial_start` date NOT NULL,
  `trial_end` date NOT NULL,
  `paid_until` date DEFAULT NULL,
  `created_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `company_id` (`company_id`),
  CONSTRAINT `subscriptions_ibfk_1` FOREIGN KEY (`company_id`) REFERENCES `companies` (`id`)
);

CREATE TABLE IF NOT EXISTS `payments` (
  `id` int NOT NULL AUTO_INCREMENT,
  `company_id` int NOT NULL,
  `amount` decimal(12,2) NOT NULL,
  `period_months` int NOT NULL,
  `gateway` varchar(30) DEFAULT NULL,
  `gateway_ref` varchar(120) DEFAULT NULL,
  `status` enum('Created','Submitted','Paid','Failed') NOT NULL DEFAULT 'Created',
  `created_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  `paid_at` timestamp NULL DEFAULT NULL,
  `plan` varchar(20) DEFAULT NULL,
  `seen_by_admin` tinyint(1) NOT NULL DEFAULT '0',
  PRIMARY KEY (`id`),
  KEY `company_id` (`company_id`),
  CONSTRAINT `payments_ibfk_1` FOREIGN KEY (`company_id`) REFERENCES `companies` (`id`)
);

CREATE TABLE IF NOT EXISTS `pricing_rates` (
  `id` int NOT NULL AUTO_INCREMENT,
  `min_tons` decimal(12,2) NOT NULL,
  `max_tons` decimal(12,2) DEFAULT NULL,
  `price_per_ton` decimal(10,2) NOT NULL,
  PRIMARY KEY (`id`)
);

CREATE TABLE IF NOT EXISTS `ship_seats` (
  `id` int NOT NULL AUTO_INCREMENT,
  `ship_id` int NOT NULL,
  `seat_type` enum('Economy','Premium','Shared Cabin','Private Cabin','Suite') NOT NULL,
  `seat_no` varchar(10) NOT NULL,
  `price` decimal(10,2) NOT NULL DEFAULT '0.00',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_ship_seat` (`ship_id`,`seat_no`),
  CONSTRAINT `ship_seats_ibfk_1` FOREIGN KEY (`ship_id`) REFERENCES `ships` (`id`)
);

CREATE TABLE IF NOT EXISTS `seat_bookings` (
  `id` int NOT NULL AUTO_INCREMENT,
  `booking_id` int NOT NULL,
  `ship_seat_id` int NOT NULL,
  `travel_date` date NOT NULL,
  `passenger_name` varchar(120) NOT NULL,
  `age` int NOT NULL,
  `gender` varchar(10) DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_seat_date` (`ship_seat_id`,`travel_date`),
  KEY `booking_id` (`booking_id`),
  CONSTRAINT `seat_bookings_ibfk_1` FOREIGN KEY (`booking_id`) REFERENCES `bookings` (`id`),
  CONSTRAINT `seat_bookings_ibfk_2` FOREIGN KEY (`ship_seat_id`) REFERENCES `ship_seats` (`id`)
);

CREATE TABLE IF NOT EXISTS `booking_payments` (
  `id` int NOT NULL AUTO_INCREMENT,
  `booking_id` int NOT NULL,
  `amount` decimal(12,2) NOT NULL,
  `status` enum('Created','Submitted','Paid','Failed') NOT NULL DEFAULT 'Created',
  `gateway` varchar(20) DEFAULT NULL,
  `gateway_ref` varchar(60) DEFAULT NULL,
  `paid_at` timestamp NULL DEFAULT NULL,
  `created_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `booking_id` (`booking_id`),
  CONSTRAINT `booking_payments_ibfk_1` FOREIGN KEY (`booking_id`) REFERENCES `bookings` (`id`)
);

-- photos and logos live in the database: Render's disk is wiped on every deploy
CREATE TABLE IF NOT EXISTS `uploads` (
  `name` varchar(64) NOT NULL,
  `mime` varchar(30) NOT NULL,
  `data` mediumblob NOT NULL,
  `created_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`name`)
);
