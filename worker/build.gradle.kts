plugins {
	application
}

group = "com.studioautomation"
version = "0.1.0"
description = "STUDIO AUTOMATION worker: performs automation tasks for the platform (ADR-0007)"

java {
	toolchain {
		languageVersion = JavaLanguageVersion.of(25)
	}
}

repositories {
	mavenCentral()
}

dependencies {
	implementation("com.microsoft.playwright:playwright:1.52.0")
	implementation("com.fasterxml.jackson.core:jackson-databind:2.18.2")
	testImplementation(platform("org.junit:junit-bom:5.12.2"))
	testImplementation("org.junit.jupiter:junit-jupiter")
	testImplementation("org.assertj:assertj-core:3.27.3")
	testRuntimeOnly("org.junit.platform:junit-platform-launcher")
}

application {
	mainClass = "com.studioautomation.worker.WorkerMain"
	applicationName = "studio-worker"
}

tasks.jar {
	manifest {
		attributes("Implementation-Version" to project.version)
	}
}

tasks.withType<Test> {
	useJUnitPlatform()
	// Tests drive the browsers installed on the machine; Playwright must not download its own.
	environment("PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD", "1")
	testLogging {
		events("passed", "skipped", "failed")
		showStandardStreams = false
	}
}
