{
  description = "Listening - Audio / YouTube MV to MusicXML Native Desktop App";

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
      packages = forAllSystems (pkgs:
        let
          pythonEnv = pkgs.python3.withPackages (ps: [
            ps.mido
            ps.pywebview
            ps.pygobject3
          ]);
          giTypelibPath = pkgs.lib.makeSearchPath "lib/girepository-1.0" [
            pkgs.gtk3
            pkgs.webkitgtk_4_1
            pkgs.libsoup_3
            pkgs.pango
            pkgs.gdk-pixbuf
            pkgs.atk
            pkgs.harfbuzz
            pkgs.glib
            pkgs.gobject-introspection
            pkgs.gst_all_1.gstreamer
            pkgs.gst_all_1.gst-plugins-base
          ];
          gstPluginPath = pkgs.lib.makeSearchPath "lib/gstreamer-1.0" [
            pkgs.gst_all_1.gstreamer
            pkgs.gst_all_1.gst-plugins-base
            pkgs.gst_all_1.gst-plugins-good
            pkgs.gst_all_1.gst-plugins-bad
            pkgs.gst_all_1.gst-libav
            pkgs.pipewire
          ];
          runtimeLibPath = pkgs.lib.makeLibraryPath [
            pkgs.gtk3
            pkgs.webkitgtk_4_1
            pkgs.libsoup_3
            pkgs.glib
            pkgs.glib-networking
            pkgs.gst_all_1.gstreamer
            pkgs.gst_all_1.gst-plugins-base
            pkgs.libpulseaudio
            pkgs.pipewire
          ];
          runtimeBinPath = pkgs.lib.makeBinPath [
            pkgs.ffmpeg
            pkgs.yt-dlp
          ];
          desktopItem = pkgs.makeDesktopItem {
            name = "listening";
            desktopName = "listening";
            comment = "Audio-to-Lead-Sheet Native Desktop App (Piano Roll + Auto-Refine)";
            exec = "listening";
            icon = "listening";
            terminal = false;
            categories = [ "AudioVideo" "Music" ];
          };
          listeningPkg = pkgs.stdenv.mkDerivation {
            pname = "listening";
            version = "0.2.0";
            src = ./.;
            dontBuild = true;

            installPhase = ''
              runHook preInstall
              mkdir -p $out/bin $out/share/listening $out/share/applications $out/share/icons/hicolor/scalable/apps

              cp -r listening tools assets scripts pyproject.toml README.md flake.nix flake.lock $out/share/listening/
              cp ${./assets/listening.svg} $out/share/icons/hicolor/scalable/apps/listening.svg
              cp ${desktopItem}/share/applications/listening.desktop $out/share/applications/listening.desktop

              cat > $out/bin/listening <<EOF
              #!${pkgs.bash}/bin/bash
              DIR="''${LISTENING_HOME:-$out/share/listening}"
              export PATH="${runtimeBinPath}\''${PATH:+:\$PATH}"
              export GI_TYPELIB_PATH="${giTypelibPath}\''${GI_TYPELIB_PATH:+:\$GI_TYPELIB_PATH}"
              export GST_PLUGIN_SYSTEM_PATH_1_0="${gstPluginPath}\''${GST_PLUGIN_SYSTEM_PATH_1_0:+:\$GST_PLUGIN_SYSTEM_PATH_1_0}"
              export LD_LIBRARY_PATH="${runtimeLibPath}\''${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
              export GIO_EXTRA_MODULES="${pkgs.glib-networking}/lib/gio/modules"
              export GTK_USE_PORTAL="''${GTK_USE_PORTAL:-1}"
              exec "${pythonEnv}/bin/python3" "\$DIR/tools/desktop.py" "\$@"
              EOF
              chmod +x $out/bin/listening
              runHook postInstall
            '';

            meta = with pkgs.lib; {
              description = "Audio / YouTube MV to MusicXML Native Desktop App (Piano Roll + MuScriptor)";
              platforms = platforms.linux;
            };
          };
        in
        {
          listening = listeningPkg;
          default = listeningPkg;
        }
      );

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
            echo "   Run ./scripts/setup-ml.sh once on a new machine to bootstrap .venv."
          '';
        };
      });
    };
}
