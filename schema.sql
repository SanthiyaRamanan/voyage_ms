CREATE DATABASE IF NOT EXISTS voyage_db CHARACTER SET utf8mb4;
USE voyage_db;

CREATE TABLE companies (
  id INT AUTO_INCREMENT PRIMARY KEY,
  company_id VARCHAR(10) UNIQUE NULL,            -- XXXA001, set on approval
  name VARCHAR(120) NOT NULL,
  country VARCHAR(60), city VARCHAR(60), address VARCHAR(255),
  email VARCHAR(120), phone VARCHAR(30), logo VARCHAR(255) NULL,
  status ENUM('Pending','Approved','Rejected','Suspended') NOT NULL DEFAULT 'Pending',
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE users (
  id INT AUTO_INCREMENT PRIMARY KEY,
  company_id INT NULL,
  role ENUM('super_admin','company_admin','customer','captain') NOT NULL,
  full_name VARCHAR(120) NOT NULL,
  employee_id VARCHAR(40), email VARCHAR(120), mobile VARCHAR(30), license_no VARCHAR(60),
  username VARCHAR(60) NOT NULL UNIQUE,
  password_hash VARCHAR(255) NOT NULL,
  is_active TINYINT(1) NOT NULL DEFAULT 1,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (company_id) REFERENCES companies(id)
);

CREATE TABLE ships (
  id INT AUTO_INCREMENT PRIMARY KEY,
  company_id INT NOT NULL,
  ship_id VARCHAR(10) NOT NULL UNIQUE,           -- 003S01
  name VARCHAR(120) NOT NULL, ship_type VARCHAR(60), reg_no VARCHAR(60),
  capacity DECIMAL(12,2),
  status ENUM('Available','Assigned','On Voyage','Inactive') NOT NULL DEFAULT 'Available',
  FOREIGN KEY (company_id) REFERENCES companies(id)
);

CREATE TABLE captain_assignments (
  id INT AUTO_INCREMENT PRIMARY KEY,
  company_id INT NOT NULL, ship_id INT NOT NULL, captain_id INT NOT NULL,
  active TINYINT(1) NOT NULL DEFAULT 1,
  started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, ended_at TIMESTAMP NULL,
  FOREIGN KEY (company_id) REFERENCES companies(id),
  FOREIGN KEY (ship_id) REFERENCES ships(id),
  FOREIGN KEY (captain_id) REFERENCES users(id)
);

CREATE TABLE ports (id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(80) NOT NULL UNIQUE);

CREATE TABLE bookings (
  id INT AUTO_INCREMENT PRIMARY KEY,
  company_id INT NOT NULL, customer_id INT NOT NULL, ship_id INT NULL,
  source_port_id INT NOT NULL, dest_port_id INT NOT NULL,
  description VARCHAR(255), weight DECIMAL(12,2), preferred_date DATE,
  status ENUM('Pending','Approved','Rejected','Cancelled') NOT NULL DEFAULT 'Pending',
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (company_id) REFERENCES companies(id),
  FOREIGN KEY (customer_id) REFERENCES users(id),
  FOREIGN KEY (ship_id) REFERENCES ships(id),
  FOREIGN KEY (source_port_id) REFERENCES ports(id),
  FOREIGN KEY (dest_port_id) REFERENCES ports(id)
);

CREATE TABLE cargo (
  id INT AUTO_INCREMENT PRIMARY KEY,
  company_id INT NOT NULL, booking_id INT NOT NULL UNIQUE,
  status ENUM('Requested','Approved','Awaiting Loading','Loading','Loaded','In Transit','Arrived','Unloading','Delivered') NOT NULL DEFAULT 'Requested',
  FOREIGN KEY (company_id) REFERENCES companies(id),
  FOREIGN KEY (booking_id) REFERENCES bookings(id)
);

CREATE TABLE voyages (
  id INT AUTO_INCREMENT PRIMARY KEY,
  company_id INT NOT NULL, booking_id INT NOT NULL UNIQUE, ship_id INT NOT NULL,
  source_port_id INT NOT NULL, dest_port_id INT NOT NULL,
  departure_date DATE, eta DATE,
  status ENUM('Planned','Ready','In Transit','Delayed','Arrived','Completed','Cancelled') NOT NULL DEFAULT 'Planned',
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (company_id) REFERENCES companies(id),
  FOREIGN KEY (booking_id) REFERENCES bookings(id),
  FOREIGN KEY (ship_id) REFERENCES ships(id),
  FOREIGN KEY (source_port_id) REFERENCES ports(id),
  FOREIGN KEY (dest_port_id) REFERENCES ports(id)
);

CREATE TABLE voyage_updates (
  id INT AUTO_INCREMENT PRIMARY KEY,
  company_id INT NOT NULL, voyage_id INT NOT NULL,
  status VARCHAR(30), latitude DECIMAL(9,6) NULL, longitude DECIMAL(9,6) NULL, note VARCHAR(255), photo VARCHAR(255) NULL,
  created_by INT NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (company_id) REFERENCES companies(id),
  FOREIGN KEY (voyage_id) REFERENCES voyages(id),
  FOREIGN KEY (created_by) REFERENCES users(id)
);

INSERT INTO ports (name) VALUES ('Chennai'),('Mumbai'),('Singapore'),('Dubai'),('Colombo');

-- Super Admin login: username = superadmin | password = Admin@123
INSERT INTO users (company_id, role, full_name, username, password_hash)
VALUES (NULL, 'super_admin', 'Super Admin', 'superadmin', 'scrypt:32768:8:1$Mszrtnh9DddWDMuH$778ee9042a4a2cab1c771e043f008cf9544dd17f90e7b7b1015bf8a1c189ed0fe68e3479b05226e3c1bb774d16f480119e4a677d7179033df4f779053a685a4a');
