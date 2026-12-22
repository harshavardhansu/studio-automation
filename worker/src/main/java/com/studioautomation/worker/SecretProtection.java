package com.studioautomation.worker;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.concurrent.TimeUnit;

/**
 * Protects the worker secret at rest (ADR-0007). On Windows it is encrypted with DPAPI for the
 * current Windows account, through PowerShell, which ships with Windows. The secret travels over
 * the process's standard input, never on a command line.
 */
final class SecretProtection {

    private SecretProtection() {
    }

    static boolean windows() {
        return System.getProperty("os.name", "").toLowerCase().contains("windows");
    }

    static String protect(String secret) throws IOException, InterruptedException {
        requireWindows();
        return powershell("""
                Add-Type -AssemblyName System.Security
                $s = [Console]::In.ReadToEnd()
                [Convert]::ToBase64String([Security.Cryptography.ProtectedData]::Protect(
                    [Text.Encoding]::UTF8.GetBytes($s), $null, 'CurrentUser'))""", secret);
    }

    static String unprotect(String protectedSecret) throws IOException, InterruptedException {
        requireWindows();
        return powershell("""
                Add-Type -AssemblyName System.Security
                $b = [Convert]::FromBase64String([Console]::In.ReadToEnd().Trim())
                [Console]::Out.Write([Text.Encoding]::UTF8.GetString(
                    [Security.Cryptography.ProtectedData]::Unprotect($b, $null, 'CurrentUser')))""", protectedSecret);
    }

    private static void requireWindows() {
        if (!windows()) {
            throw new IllegalStateException("Protecting the worker secret is implemented for Windows (DPAPI) only.");
        }
    }

    private static String powershell(String script, String input) throws IOException, InterruptedException {
        Process p = new ProcessBuilder(List.of("powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script))
                .redirectErrorStream(false).start();
        try (OutputStream in = p.getOutputStream()) {
            in.write(input.getBytes(StandardCharsets.UTF_8));
        }
        String out = read(p.getInputStream());
        String err = read(p.getErrorStream());
        if (!p.waitFor(60, TimeUnit.SECONDS)) {
            p.destroyForcibly();
            throw new IOException("PowerShell did not finish in time.");
        }
        if (p.exitValue() != 0 || out.isBlank()) {
            throw new IOException("DPAPI via PowerShell failed (exit " + p.exitValue() + "): " + err.strip());
        }
        return out.strip();
    }

    private static String read(InputStream stream) throws IOException {
        ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        stream.transferTo(buffer);
        return buffer.toString(StandardCharsets.UTF_8);
    }
}
