"""Render a plot through the Linux distribution's GdkPixbuf SVG module."""
import sys


def main():
    import gi
    gi.require_version("GdkPixbuf","2.0")
    from gi.repository import GdkPixbuf
    source, target, kind = sys.argv[1:4]
    if len(sys.argv)==6:
        pixels=GdkPixbuf.Pixbuf.new_from_file_at_scale(source,int(sys.argv[4]),int(sys.argv[5]),False)
    else:
        pixels=GdkPixbuf.Pixbuf.new_from_file(source)
    pixels.savev(target,kind,[],[])


if __name__=="__main__":
    main()
