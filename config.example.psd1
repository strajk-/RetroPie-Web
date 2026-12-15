# How tools\deploy.ps1 and tools\pull.ps1 reach your Pi.
# Copy this file to local\config.psd1 and fill in your values; local\ is never shared.
@{
    # Name or IP address of the Pi
    Host   = 'retropie.local'

    # SSH user (the one that runs EmulationStation; it needs passwordless sudo)
    User   = 'pi'

    # Private key for that user; ~ means your home folder
    SshKey = '~/.ssh/id_ed25519'
}
