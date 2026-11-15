import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";

/** Spinnable GLB viewer (Three.js). Shows a note when the model cannot load; never throws into the page. */
export default function ThreeViewer({ url }: { url: string }) {
  const host = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    let disposed = false;
    let frame = 0;
    try {
      const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
      const w = el.clientWidth || 320, h = el.clientHeight || 240;
      renderer.setSize(w, h);
      renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
      el.appendChild(renderer.domElement);
      const scene = new THREE.Scene();
      const camera = new THREE.PerspectiveCamera(40, w / h, 0.01, 100);
      camera.position.set(0, 0.6, 2.4);
      scene.add(new THREE.AmbientLight(0xffffff, 1.2));
      const dir = new THREE.DirectionalLight(0xffffff, 2);
      dir.position.set(2, 3, 4);
      scene.add(dir);
      const controls = new OrbitControls(camera, renderer.domElement);
      controls.autoRotate = true;
      controls.autoRotateSpeed = 2;
      new GLTFLoader().load(
        url,
        (gltf) => {
          if (disposed) return;
          const box = new THREE.Box3().setFromObject(gltf.scene);
          const size = box.getSize(new THREE.Vector3()).length() || 1;
          gltf.scene.scale.setScalar(1.6 / size);
          box.setFromObject(gltf.scene);
          gltf.scene.position.sub(box.getCenter(new THREE.Vector3()));
          scene.add(gltf.scene);
        },
        undefined,
        () => !disposed && setFailed(true),
      );
      const tick = () => {
        frame = requestAnimationFrame(tick);
        controls.update();
        renderer.render(scene, camera);
      };
      tick();
      return () => {
        disposed = true;
        cancelAnimationFrame(frame);
        controls.dispose();
        renderer.dispose();
        renderer.domElement.remove();
      };
    } catch {
      setFailed(true);
    }
  }, [url]);

  if (failed) return <p className="muted">The 3D model could not be shown in this browser.</p>;
  return <div ref={host} className="viewer" aria-label="3D model, drag to rotate" />;
}
