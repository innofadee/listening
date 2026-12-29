{
  description = "Listening - Audio / YouTube MV to MusicXML draft pipeline for Singphony";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
  };

  outputs = { self, nixpkgs }:
    let
      supportedSystems = [ "x86_64-linux" "aarch64-linux" ];
      forAllSystems = f: nixpkgs.lib.genAttrs supportedSystems (system:
        f (import nixpkgs { inherit system; }));
    in
    {
      devShells = forAllSystems (pkgs: {
        default = pkgs.mkShell {
          packages = with pkgs; [
            python312
            ffmpeg
            yt-dlp
            libsndfile
            portaudio
            gcc
            pkg-config
            stdenv.cc.cc.lib
          ];

          env = {
            LD_LIBRARY_PATH = pkgs.lib.makeLibraryPath [
              pkgs.stdenv.cc.cc.lib
              pkgs.zlib
              pkgs.zstd
              pkgs.libsndfile
              pkgs.libdrm
              pkgs.numactl
            ];
          };

          shellHook = ''
            echo "🎧 Listening dev shell ready (Python $(python3 --version | cut -d' ' -f2))"
            echo "   Create/use .venv for heavy ML packages (torch, demucs, faster-whisper, librosa)."
          '';
        };
      });
    };
}
